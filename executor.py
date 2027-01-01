#!/usr/bin/env python3
"""
Auto-placement executor (Oct 23 spec; LIVE phase 1 added Oct 26). Real orders happen ONLY when the repo variable
EXEC_LIVE is "on": phase-1 plays on the coded rules AGREE (Oct 30; Muse is a veto, EXEC_RULES_LIVE=0 restores the gate),
$300 to win, best after-fee price on ProphetX / Kalshi / Polymarket US / Novig, resting bids Novig then Kalshi; refused on
STOP, the $415 per-order cap and the $3,000 global daily stop (plus $2,000 per lane on R1 and Board). Everything else stays a dry run. It reads Muse's AUTO-PLACE VERDICTS emails, runs every skip check, prices all 4
books after fees, sizes the stake, and emails what it WOULD have placed.

Verdict email (from Muse, to the Bets address): subject contains "AUTO-PLACE VERDICTS"; body holds a JSON array of
plays. Each play needs: play_key, sport, game ("Away @ Home", as in alerts.json), bet (alert text as in alerts.json,
e.g. "Oklahoma City Thunder -8.5 (-108)"), start_utc. Optional: late (bool).
Array plays are AGREE. A play with a "verdict" field other than AGREE is never placed. Deliberate kills go on their own
plain-text line, one per play: DISAGREE: {"sport": "NBA", "game": "Away @ Home", "bet": "<alert text>"} -> clears the
watchdog only. An email may carry an empty array [] plus DISAGREE lines.

Public repo: the Actions log prints counts only. Everything else goes by email.
"""
import collections
import email
import email.utils
import email.header
import hashlib
import imaplib
import json
import math
from concurrent.futures import ThreadPoolExecutor
import os
import re
import smtplib
import time
import urllib.request
import uuid   # Nov 11: client-side id for the write-ahead order intent
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText

import book_check as bc
import liquidity_monitor as lm
try:   # Nov 11: fee-model stamp for the ledger's fee_basis (logging only; never a gate)
    from clv_std import FEE_MODEL
except Exception:
    FEE_MODEL = None
import agree_rules
import novig_reconcile as nvr
import pmus_fee as pf
import lane2   # Nov 4: Lane 2 LOW-limit sharp alerts, DRY RUN ONLY (Peter 4:01 PM "no live play")
import positions
import px_live
import book_live
import registry
import line_value as lvcalc        # Nov 12: the replacement conversion. Decides ONLY when LINE_VALUE_MODE == "live" (Peter flips it)
import line_value_shadow as lvsh   # Nov 12: line-value SHADOW capture - records, never decides


def lv_mode():
    """'shadow' (default: legacy decides, replacement records) or 'live' (replacement decides line conversions).
    The switch is the repo variable LINE_VALUE_MODE; nothing in code sets it."""
    return "live" if (os.environ.get("LINE_VALUE_MODE") or "shadow").strip().lower() == "live" else "shadow"


def lv_credit(cv, alert_cost, tol):
    """Express a convert() result as the probability credit the legacy gate shape understands, so c_eq/thr stay
    comparable in logs: c_eq_q = prob(am_q) - credit  <=>  prob(am_q) <= max_prob."""
    return cv["max_prob"] - (alert_cost + tol)

UNIT = float(os.environ.get("EXEC_UNIT", "") or "300")          # + money: risk UNIT; - money: risk to win UNIT
# Nov 12 (Peter, "no more muse verdicts"): default was "both", and NO workflow sets EXEC_SOURCE, so
# every run was still dialling Gmail twice for an agent that has been dropped - read_verdicts() on
# the pre-order path and the no-verdict watchdog after orders. Both are gated on this one name
# (read_verdicts when SOURCE is muse|both, watchdog_once returns early unless SOURCE == "both"), so
# "rules" turns off both without deleting the plumbing: set EXEC_SOURCE=both to put Muse back.
#
# This REMOVES a veto, which would matter if any veto could still arrive. Muse's verdicts were the
# only source of one and Muse sends nothing now, so there is no veto to lose. Measured cost removed:
# 1.3s verdicts + 3.5s watchdog per pass, and the "[Muse] " tag leaves src_tag().
# Nov 13 (Peter): "Muse is permanently retired. Make sure no configuration setting can
# accidentally reactivate Muse or its veto." SOURCE is now a CONSTANT and EXEC_SOURCE is no longer
# read, so no variable, secret or workflow env can bring the verdict reads or the watchdog back.
#
# NO BEHAVIOUR CHANGES TODAY. EXEC_SOURCE was unset everywhere, so SOURCE already evaluated to
# "rules"; every expression that reads it gives the identical answer before and after:
#     SOURCE == "both"              -> False, both  (the "[Muse] " tag)
#     SOURCE not in ("both",)       -> True,  both  (watchdog returns early)
#     SOURCE in ("muse", "both")    -> False, both  (verdict reads skipped)
#     SOURCE in ("rules", "both")   -> True,  both  (rule_plays still runs)
#
# Pinning also closes a worse door than reactivation: EXEC_SOURCE=muse would have made that last
# line False and SILENTLY SWITCHED OFF the coded rules lane - Phase 1 would have had no plays at
# all, driven only by verdicts that no longer arrive.
#
# The plumbing (read_verdicts, watchdog_once) is left in place deliberately: deleting it is a
# larger change than retiring it, and unreachable code places no bets. test_no_muse.py asserts it
# stays unreachable.
SOURCE = "rules"
RULES_LOOKBACK_H = 6                                             # coded rules look at alerts first sent in the last 6 h
MIN_LEAD_MIN = float(os.environ.get("EXEC_MIN_LEAD_MIN", "") or "60")
CAP_LINE = -130                                                  # spreads/totals: never worse than -130
# Dec 17 (Peter, 3:41 PM: "Extend the existing unreadable-position safeguard to every live order path across all venues,
# including resting bids, replacements, repricing and partial-fill remainders"). The run's position-read verdict, set
# where `blind` is computed. None = not read this run -> fail closed. Checked at the top of live_order() and rest_bid(),
# the only two functions that send an order to any venue. Cancels and exposure-reducing actions never pass through
# either, so they are untouched.
POSITIONS_BLOCK = {"venues": None, "why": ""}


def positions_block_why():
    """'' when every venue's positions were read this run; otherwise the refusal reason (fail closed)."""
    v = POSITIONS_BLOCK.get("venues")
    if v is None:
        return "positions not read this run - exposure unverifiable, no live order on any venue (fail closed)"
    if v:
        return (f"positions unreadable on {', '.join(v)} - exposure unverifiable, no live order on any venue"
                + (f" ({str(POSITIONS_BLOCK.get('why') or '')[:120]})" if POSITIONS_BLOCK.get("why") else ""))
    return ""


BLIND_STREAK_AT = 5   # Nov 11 (Peter): consecutive blind runs before the POSITIONS UNREADABLE push.
                      # Notification cadence ONLY - it does not change when the bot goes blind, and
                      # a blind run still places nothing on any venue, exactly as before.
PMUS = "https://gateway.polymarket.us"
PMUS_FEE = pf.taker()        # Polymarket US taker. pmus_fee is the single source of truth: legacy 0.06,
                             # schedule 0.095 when the account tier is unverified.
# ELIGIBILITY FREEZE (Peter, Nov 6): correcting the taker fee DOWN makes every Polymarket US net
# price better, so a raw price that used to miss the -130 cap or the alert threshold could now
# clear it. That would be the correction CREATING a bet, which Peter prohibited. So selection and
# economics use the active model, while the eligibility GATES price Polymarket US at the STRICTER
# of the Nov 6 freeze and the active rate. The correction can therefore improve which venue we
# choose, and can never make a bet eligible that was not eligible before.
#
# Nov 18: this was a fixed 0.0695, which was the stricter number only while the model charged 0.06.
# Once the applicable rate is 0.095 a frozen 0.0695 becomes the LENIENT side, and the gate would be
# accepting trades priced below the conservative rate - exactly what Peter asked be made impossible.
# pmus_fee.gate_coef() is max(freeze, active), which is right in both regimes.
PMUS_QUAL_FEE = pf.gate_coef()
PMUS_LEAGUES = {"NFL": ["nfl"], "NBA": ["nba"], "NHL": ["nhl"], "MLB": ["mlb"], "NCAAF": ["cfb", "ncaaf", "college-football"],
                "NCAAB": ["cbb", "ncaab", "college-basketball"]}
BANNED_SPORTS = {"UFC", "MMA", "BOXING", "TENNIS", "ATP", "WTA", "SOCCER", "EPL", "MLS", "LA LIGA", "SERIE A",
                 "BUNDESLIGA", "LIGUE 1", "LIGA MX", "UCL"}
BANNED_WORDS = ("parlay", "1h", "1q", "first half", "1st half", "first quarter", "1st quarter", "home run", " hr ")
BOOKS = ("novig", "prophetx", "kalshi", "polymarket_us")
LOG = []   # counts only for the public log
VSTAT = collections.Counter()   # Nov 18 (Peter): (venue, check verdict) -> count, for the public log
# Nov 18 (Peter, authorized): VSTAT answers "did a market match" and NOTHING else - its "ok" means the
# ladder held at least one priced level, which is not the same claim as "a price we could take". The
# executor already computes the rest on every alert and throws it away, so nothing visible could say
# whether Polymarket US is missing our line, priced out of contention, short of size, or simply never
# reached because the order is already full. Those four have DIFFERENT remedies, so they get four
# counters rather than one verdict.
#   Q1 match     (venue, mtype, exact|off-line|no-market)
#   Q2 price     (venue, vs-alert) and (venue, vs-novig), plus which venue held the best net price
#   Q3 liquidity (venue, size at our number as a MULTIPLE of the unit - never a dollar amount)
#   Q4 routing   (venue, trigger|pos2|pos3|pos4|absent) from the order actually applied
QSTAT = collections.Counter()


def _qbucket(dollars, unit):
    """Size at our number, as a share of the stake. Buckets only: the public log prints no dollars."""
    try:
        u = float(unit or 0)
        d = float(dollars or 0)
        if u <= 0:
            return "unit?"
        if d <= 0:
            return "none"
        r = d / u
        return ">=2x unit" if r >= 2 else ("1-2x unit" if r >= 1 else ("0.25-1x unit" if r >= 0.25 else "<0.25x unit"))
    except Exception:
        return "unit?"


def _qstat_q(b, r):
    """Dec 14: the price Q2 compares - the same fallback evaluate() and revalidate() use. Only the Kalshi/PM US
    ladder (bc.ladder_result) carries best_price_american_qual; px_check and Novig's check_alert never did, so from
    Nov 18 every ProphetX and Novig quote was counted "no priced level" and neither could ever win "best net price"
    or appear in "vs novig". The gate itself was never affected - it falls back to qual_price(). Measurement only."""
    r = r or {}
    if str(r.get("status") or "") != "ok":
        return None
    q = r.get("best_price_american_qual")
    if q is None and b != "polymarket_us":   # PM US keeps failing closed, as in the gate
        q = qual_price(r.get("best_price_american"), b)
    return q


def qstat_record(res, mtype, price, unit=None):
    """Record Q1-Q3 for one alert across all four venues. MEASUREMENT ONLY.

    Wrapped whole in try/except on purpose: this runs inside the live order pass every five minutes and
    must never be able to break it. A counter that can kill an order pass is worse than no counter.
    """
    try:
        unit = UNIT if unit is None else unit
        best, bestv = None, None
        for b, r in (res or {}).items():
            st = str((r or {}).get("status") or "none")
            if st != "ok":
                QSTAT[(b, "match", f"no-market ({st[:18]})")] += 1
                continue
            QSTAT[(b, "match", f"{mtype}: " + ("exact line" if (r or {}).get("exact_line") else "off our line"))] += 1
            q = _qstat_q(b, r)
            if q is None:
                QSTAT[(b, "price", "no priced level")] += 1
                continue
            if price is not None:
                QSTAT[(b, "price", "beats our number" if q > price
                       else ("at our number" if q == price else "worse than our number"))] += 1
            QSTAT[(b, "liquidity", _qbucket((r or {}).get("dollars_at_alert_price_or_better"), unit))] += 1
            if best is None or q > best:
                best, bestv = q, b
        if bestv:
            QSTAT[(bestv, "best net price", "won the comparison")] += 1
        nq = _qstat_q("novig", (res or {}).get("novig"))
        for b, r in (res or {}).items():
            if b == "novig":
                continue
            q = _qstat_q(b, r)
            if q is None:
                continue
            if nq is None:
                QSTAT[(b, "vs novig", "novig had no price")] += 1
            else:
                QSTAT[(b, "vs novig", "better" if q > nq else ("same" if q == nq else "worse"))] += 1
    except Exception:
        pass


def log_report():
    """Print LOG. Nov 12 (Peter, item 3): LOG was APPEND-ONLY - 49 append sites and not one reader.

    Every one of them wrote to a list that was discarded at process exit, so none of it has ever
    reached the Actions log or the email. The cost of that is specific: _mirror_manual's docstring
    says "its only product is the agreement line in the log, which is the evidence for whether the
    switch is ever safe to make", and that line has gone nowhere since the mirror was written. The
    manual-notes switch could not have been justified on any evidence, because none was being kept.

    This is the same failure as board_clv_check reporting 0 of 54: I went looking for the mirror's
    verdict in the Actions log, then in the email, and concluded the mirror had not produced one.
    The instrument was the fault both times.

    Counts only: all 49 entries are status and count strings - no stake, balance, price or bet
    text - which is what makes them printable in a public repo's log."""
    if not LOG:
        return
    # Nov 18: the Actions step env dump already shows PMUS_FEE_MODEL arriving. That proves DELIVERY,
    # not that the code resolved it - two different claims, and reading one as the other is exactly how
    # EXEC_BOARD_FEE_BASIS got reported as off while production had it on. This prints what the process
    # actually computed. Coefficients only: no stake, balance, price or bet text.
    print(f"PMUS fee model: {pf.MODEL} (taker {pf.taker()}, gate {PMUS_QUAL_FEE}, "
          f"floor basis {pf.floor_coef()}, maker {pf.maker()})")
    # Nov 18: the exposure reconciliation, counts only - no dollars in a public log. "venue evidence"
    # says whether the Novig snapshots were readable at all; without them nothing is released.
    _ve = VENUE["why"]
    _state = ("not attempted" if _ve.startswith("NOT ATTEMPTED")
              else "LOADED" if _ve.startswith("ok") else "FAILED")
    print(f"exposure reconciliation: {_state} - {_ve}; "
          f"legs released {VENUE['released']}, adjusted to actual fill {VENUE['adjusted']}")
    if QSTAT:
        print("venue opportunity (counts only; no dollars - liquidity is a multiple of the stake):")
        for _b in sorted({k[0] for k in QSTAT}):
            for _dim in ("match", "price", "vs novig", "liquidity", "best net price", "routing", "reach"):
                _p = ", ".join(f"{k[2]} {v}" for k, v in sorted(QSTAT.items())
                               if k[0] == _b and k[1] == _dim)
                if _p:
                    print(f"  {_b:<15} {_dim:<15} {_p}")
    if VSTAT:
        print("venue check verdicts (counts only):")
        for _b in sorted({k[0] for k in VSTAT}):
            _parts = ", ".join(f"{k[1]} {v}" for k, v in sorted(VSTAT.items()) if k[0] == _b)
            print(f"  {_b:<15} {_parts}")
    # Nov 23 (Peter, priority 1: "verify alerts are delivered, especially failures requiring STOP"). Successes were
    # never logged, so a quiet log could not tell "delivered" from "nothing sent". Counts only.
    print("notifications (counts only): " + ("; ".join(f"{ch} {st} {n}" for (ch, st), n in sorted(NOTIFY.items()))
                                             if NOTIFY else "none sent this run"))
    print(f"LOG ({len(LOG)} line(s); counts only)")
    for _l in LOG:
        print(f"  {_l}")


def gmail():
    user = os.environ.get("GMAIL_ADDRESS", "").strip()
    pw = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    to = os.environ.get("EMAIL_TO", "").strip() or user
    if not (user and pw):
        raise SystemExit("Email not configured.")
    return user, pw, to


# ---------------------------------------------------------------- verdicts in, dedupe
RULES = "r2"   # bump when routing rules change so open plays are re-evaluated once (r2: equivalent-price lines, Oct 23)


def pid(play_key):
    return "xpid" + hashlib.sha1((RULES + "|" + play_key).encode()).hexdigest()[:12]


def notify_once(p, head, res=None):
    """True when THIS run owns the send for this play's current notification state.

    Nov 19 (Peter, A): "use the existing ReportClaim mechanism ... writes only notification
    tokens/state and does not alter execution, fills, exposure, risk or grading." registry's
    claim_token is that mechanism - an atomic read-modify-write under a sha lock on the
    notification store, which is what stopped 27 Kalshi fills going out 70+ times on 11 Nov.

    The token carries the STATE (see notify_tok), so this suppresses a repeated poll or a workflow
    restart and NEVER suppresses a correction: STATUS UNKNOWN and a later FILLED are different
    tokens and both send.

    FAILS OPEN, deliberately. If the store cannot answer, this returns True and the message goes
    out. Being told twice is the right failure for money information; being told nothing is not -
    the same choice live_play_alert already makes when its map is unavailable.
    """
    try:
        if not registry.enabled():
            return True
        return bool(registry.claim_token(notify_tok(p, head, res)))
    except Exception as ex:
        LOG.append(f"notify claim unavailable ({type(ex).__name__}) - sending rather than risking silence")
        return True


def fq_read(x):
    """(known, quantity) for a venue row's filled quantity. Nov 19 (Peter, safeguard 2): "Null,
    missing or unreadable fill quantity is UNKNOWN." `int(x.get("filled_qty") or 0)` answered a
    MISSING quantity with a confident 0, which then satisfied every "nothing filled" test below it
    - and raised on a non-numeric value, which would have killed the whole report. One reader so a
    new caller cannot quietly reintroduce either."""
    x = x or {}
    if x.get("fill_read") is False:
        return False, 0          # the runner says outright that it could not read the fill
    raw = x.get("filled_qty")
    n = lm.num(raw) if raw is not None else None
    return (n is not None), (int(n) if n is not None else 0)


STALE_UNKNOWN_MIN = 10.0   # a fill-or-kill settles in seconds; a GTT is handled by _expire


def stale_unknown(x):
    """True when this row has NO read fill and is too old to still be settling.

    Nov 19 (Peter, priority 2: "Unknown, pending and expired-but-unverified orders must not
    silently disappear"). Two guards used to drop exactly these rows:

      _final()  - "is any record final?" gates the WHOLE report. It answers False for a
                  PENDING/SENT/UNKNOWN row with no read fill, so on a day when every Novig row is
                  unknown - which is the current state, 0 of 29 with a fill read - the reporter
                  returned before building a single message. Not a wrong message: no message.
      the loop  - skipped the same rows individually.

    Both exist for a good reason: a row that is seconds old is genuinely still in flight and
    reporting it would spam the phone every five minutes. So the test is AGE, not status. Past
    STALE_UNKNOWN_MIN an unresolved money event is exactly what Peter needs to see, and the report
    token carries the state, so it goes out once and not once per pass.
    """
    x = x or {}
    if fq_read(x)[0]:
        return False                      # the fill WAS read; the normal paths handle it
    if x.get("_unresolved"):
        return True                       # expiry has passed with the quantity unread
    t = x.get("updated_utc") or x.get("placed_utc")
    try:
        when = datetime.fromisoformat(str(t).strip().replace("Z", "+00:00"))
    except Exception:
        return True                       # no usable timestamp: report rather than drop it
    if not when.tzinfo:
        when = when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - when).total_seconds() / 60.0 >= STALE_UNKNOWN_MIN


def novig_head(x):
    """The ONE head for a Novig snapshot row, so the reporter cannot grow a second opinion.

    Nov 19 (Peter, PRIORITY 1). The states and what each one requires:
      REFUSED / REJECTED  - the venue refused the request; nothing was placed.
      FILLED              - a read quantity that covers the whole order.
      PARTIAL FILL        - a read quantity above zero.
      RESTING             - status OPEN. "nothing filled yet" only when the zero is PROVEN;
                            otherwise the head says the matched quantity is not confirmed.
      NO FILL             - BOTH an authoritative terminal status (CANCELED/CANCELLED/EXPIRED)
                            AND a zero the venue actually reported. Either alone is not evidence.
      STATUS UNKNOWN      - everything else, including an unread quantity and an unrecognised or
                            empty status. This was previously the ELSE for NO FILL, which is how
                            "[BOARD V4] NOVIG NO FILL ... nothing traded" went out on an order that
                            had MATCHED $203.50: any status the reporter did not recognise became a
                            positive claim that nothing traded.
    """
    st = str(x.get("status") or "?").upper()
    q, fq = int(x.get("qty") or 0), fq_read(x)[1]
    if st in ("REFUSED", "REJECTED"):
        return f"NOVIG {st}"
    if q and fq >= q:
        return "NOVIG FILLED"
    if fq > 0:
        return "NOVIG PARTIAL FILL"
    if st == "OPEN":
        return ("NOVIG RESTING (nothing filled yet)" if fq_zero_proven(x)
                else "NOVIG RESTING - MATCHED QUANTITY NOT CONFIRMED")
    if st in ("CANCELED", "CANCELLED", "EXPIRED") and fq_zero_proven(x):
        return "NOVIG NO FILL"
    return "NOVIG STATUS UNKNOWN - VERIFY"


def fq_zero_proven(x):
    """True only when a ZERO matched quantity on this row is backed by an actual venue read.

    Nov 19 (Peter: "an unknown fill can never become a confirmed zero"). The asymmetry is the
    point: a POSITIVE quantity needs no flag, because nothing but a read can produce one, while a
    ZERO is exactly what a failed read used to look like. So a zero is believed only with
    fill_read True. Rows written before that flag existed therefore never claim a no-fill - they
    report STATUS UNKNOWN, which is the honest answer for a row whose fill was never provably read.
    """
    k, q = fq_read(x)
    return bool(k and q == 0 and (x or {}).get("fill_read") is True)


def notify_tok(p, head, res=None):
    """The dedupe token for ONE notification state of one play.

    Nov 19 (Peter): "Each meaningful state transition should generate one notification. Repeated
    polls or workflow restarts must not generate duplicate messages. A later partial fill, full
    fill or confirmed cancellation must still produce its own update." And: a correction must
    never be suppressed - an order reported STATUS UNKNOWN that later confirms FILLED has to send.

    So the token carries the STATE, not just the play: head, order id and the filled amount. Two
    polls of an unchanged order build the same token and the second is suppressed; UNKNOWN ->
    FILLED, or PARTIAL $100 -> FULL $206, build different tokens and both send. This is the same
    rule ReportClaim already uses for Kalshi fills ("only a byte-identical repeat collides"),
    applied to the order path rather than re-invented beside it.
    """
    res = res or {}
    fs = res.get("filled_stake")
    state = "|".join([play_id(p), str(head or ""), str(res.get("order_id") or ""),
                      "unread" if fs is None else f"{float(fs):.2f}"])
    return "xntf" + hashlib.sha1(state.encode()).hexdigest()[:12]


def play_id(p):
    """The one id that ties a play's whole notification thread together, or 'unavailable'.

    Nov 19 (Peter): "Every message must carry the same unique play ID so the entire lifecycle is
    linked." It is pid() over the play's own key - the token the run already uses for dedupe - so
    the id on the phone is the id in the registry. Peter's standing rule that missing information
    is named rather than invented applies here too: no key means no id, never a made-up one.
    """
    try:
        k = (p or {}).get("play_key") or derive_key(p or {}) or ""
        return pid(k) if k else "unavailable"
    except Exception:
        return "unavailable"


# Nov 12 (Peter: "eliminate the 832-second live_guards delay"). MEASURED on run 43311690235:
# live_guards took 832.2s of a 1012-second pass while bot_orders' own brackets INSIDE it read 2.6s
# (Gmail) and 0.2s (private store). The registry work was never the cost - the connection around it
# was. Pass 2 of that same run then died with imaplib.IMAP4.abort: socket error: EOF.
#
# IMAP4_SSL was constructed with NO timeout, so its socket blocks indefinitely: a stalled connect,
# login or select waits on the TCP stack rather than failing. That is how one run spends fourteen
# minutes before reaching an order decision that itself takes five seconds.
#
# A timeout is the FAIL-CLOSED direction, not a weakening. Every caller already treats an IMAP
# failure as "could not verify": live_guards catches it and refuses ("live guard check failed -
# fail closed"), bot_orders returns None which refuses live orders, read_manual marks the window
# partial and asserts no completeness. A hang, by contrast, is strictly worse than an error - it
# blocks every lane AND risks the run being killed mid-work, which CLAUDE.md records as able to
# strand an order outside the registry.
#
# 60s is well clear of every measured operation (batched dedupe searches 0.5s, the registry read
# 2.6s, the slowest single fetch a few seconds), so it bounds a hang without touching normal work.
IMAP_TIMEOUT_S = float(os.environ.get("IMAP_TIMEOUT_S") or "60")


def imap_open():
    user, pw, _ = gmail()
    M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=IMAP_TIMEOUT_S)
    M.login(user, pw)
    M.select('"[Gmail]/All Mail"', readonly=True)
    return M


class _LazyIMAP:
    """A Gmail connection that is opened on FIRST USE, not on principle.

    Nov 12 (Peter: "not just a timeout masking the problem"). live_guards() opened IMAP before
    every bot_orders() call, but bot_orders only TOUCHES Gmail when the private store cannot answer
    - and _bot_orders_finish() only touches it inside its loop over UNRESOLVED INTENTS, of which
    production currently has zero. So on the common path the connection was opened, authenticated,
    a mailbox selected and then closed again without a single command being sent.

    That connect is where the 832 seconds went. The timeout bounds a hang; this removes the dial.

    Forwards every attribute to the real connection, so bot_orders, subject_hits, intent_cleared and
    gsearch_strict use it unchanged. If imap_open() fails, the error propagates on first use exactly
    as it did when the open was eager - live_guards catches it and refuses, so fail-closed is
    untouched. Nothing is skipped: the FIRST caller that needs Gmail still gets Gmail."""

    def __init__(self):
        self._m = None
        self.opened = False

    def _conn(self):
        if self._m is None:
            self._m = imap_open()
            self.opened = True
        return self._m

    def __getattr__(self, name):          # only reached for attributes we do not define
        return getattr(self._conn(), name)

    def close(self):
        if self._m is not None:
            imap_close(self._m)
            self._m = None


def imap_close(M):
    """Logout is a courtesy, never a result. Nov 8: Gmail dropped the socket on imap_close(M) and
    failed signal-alerts run 42510394524 AFTER every piece of its work was done - a completed run
    reported as a failure. A send on a half-closed TLS socket raises SSLEOFError/IMAP4.abort, and
    there is nothing to recover: the mailbox was opened readonly and the server reaps the session
    anyway. So never let the close fail the caller. Use this everywhere instead of imap_close(M)."""
    try:
        M.logout()
    except Exception:
        pass


def gsearch(M, query):
    typ, data = M.uid("SEARCH", "X-GM-RAW", '"' + query.replace('"', '') + '"')
    return (data[0].split() if typ == "OK" and data and data[0] else [])


def gsearch_strict(M, query):
    """gsearch that RAISES on a failed search (for safety checks that must fail closed)."""
    typ, data = M.uid("SEARCH", "X-GM-RAW", '"' + query.replace('"', '') + '"')
    if typ != "OK":
        raise RuntimeError("Gmail search failed")
    return data[0].split() if data and data[0] else []


INTENT_SUBJECT_PREFIX = "Bets LIVE: order intent"   # what journal_intent sends
INTENT_CLEAR_PREFIX = "INTENT CLEARED"              # Peter's manual authorization. THE BOT NEVER SENDS THIS.
# Nov 12 (Peter/Muse): the bot's OWN resolution of an intent whose order was NEVER TRANSMITTED.
# NOT a substitute for INTENT CLEARED, and never emitted where a venue call happened. It is sound
# only because every "refused" return in book_live.novig_place, kalshi_place and pmus_place sits
# strictly BEFORE that function's POST, and every refuse() site voided below runs before any
# *_place() call at all. A never-transmitted order cannot exist at the venue, so there is nothing to
# reconcile and nothing for Peter to confirm by hand. status == "error" is the opposite case - the
# request MAY have reached the venue - and is deliberately NOT voided: it still latches.
INTENT_VOID_PREFIX = "Bets LIVE: order intent VOID"


_GM_LABELS = re.compile(rb"X-GM-LABELS\s*\(([^)]*)\)", re.I)


def _gm_labels(meta):
    """Exact Gmail label tokens from an IMAP FETCH METADATA line only - never header or body bytes.

    Nov 11 (Peter): the previous version joined every byte of the FETCH response and looked for the
    text \\Sent anywhere in it. The response includes the fetched headers, so an INBOUND message
    whose SUBJECT merely contained \\Sent would have been read as carrying the \\Sent label and
    would have cleared an order intent. Authorization must never read attacker-supplied bytes.

    Returns a set of normalised tokens (quotes stripped, a wire-escaped \\\\Sent folded to \\Sent)."""
    m = _GM_LABELS.search(meta or b"")
    if not m:
        return set()
    out = set()
    for tok in re.findall(rb'"[^"]*"|\S+', m.group(1)):
        t = tok.decode("utf-8", "ignore").strip('"')
        if t.startswith("\\\\"):
            t = t[1:]
        out.add(t)
    return out


def _addr(header):
    """The bare address out of a From/Sender header ('Peter G <a@b.com>' -> 'a@b.com'), lowercased."""
    return (email.utils.parseaddr(header or "")[1] or "").strip().lower()


def authorized_senders():
    """Addresses allowed to clear an order intent: the account itself and EMAIL_TO. Nothing else.
    Nov 11 (Peter): "only an authorized sender can clear an unresolved order intent."
    Raises if the account is not configured, so an unconfigured run cannot clear anything."""
    user, _pw, to = gmail()
    return {a for a in (_addr(user), _addr(to)) if a}


def subject_hits(M, needle, prefix, days=4, senders=None):
    """UIDs whose SUBJECT contains `needle` AND whose real Subject header starts with `prefix`.

    Nov 11. Subject-only, never the body: the first version of the intent clearance searched
    X-GM-RAW for a token that the intent email's OWN BODY contained, so every intent cleared
    itself the moment it was written and the fail-closed guard could never fire. Searching
    subjects with a prefix the bot never emits removes that whole class of self-match.

    IMAP SUBJECT is a substring match (the Oct 27 bug: dry-run mail read as live), so the real
    header is always re-checked. Raises on any failed search or fetch, so callers fail closed."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
    typ, data = M.uid("SEARCH", None, "SUBJECT", '"' + str(needle).replace('"', '') + '"', "SINCE", since)
    if typ != "OK":
        raise RuntimeError("Gmail subject search failed")
    out = []
    for uid in (data[0].split() if data and data[0] else []):
        typ, d = M.uid("FETCH", uid, "(X-GM-LABELS BODY.PEEK[HEADER.FIELDS (SUBJECT FROM SENDER)])")
        if typ != "OK" or not d or not d[0]:
            raise RuntimeError("Gmail header fetch failed")
        msg = email.message_from_bytes(d[0][1] if isinstance(d[0], tuple) else d[0])
        subj = str(email.header.make_header(email.header.decode_header(msg.get("Subject") or "")))
        if not (subj.startswith(prefix) and str(needle) in subj):
            continue
        if senders is not None:
            # A From header PROVES NOTHING - anyone can forge it, and this mailbox is
            # [Gmail]/All Mail, which includes RECEIVED mail. So authorization is the \Sent
            # label: a message reaches Sent only by being sent THROUGH the authenticated
            # account, which no forged inbound message can do. Credentials, not a header.
            # METADATA ONLY. d[0][0] is the FETCH metadata line; d[0][1] is the fetched header
            # payload, which is attacker-supplied and is never consulted for authorization.
            meta = d[0][0] if (isinstance(d[0], tuple) and len(d[0]) > 1) else b""
            if "\\Sent" not in _gm_labels(meta):
                continue
            # Belt and braces, after the label: the address must still be an authorized one.
            frm, snd = _addr(msg.get("From")), _addr(msg.get("Sender"))
            if frm not in senders or (snd and snd not in senders):
                continue
        out.append(uid)
    return out


def intent_cleared(M, cid):
    """True only for a DISTINCT, AUTHENTICATED, MANUAL authorization: an email whose SUBJECT starts
    with 'INTENT CLEARED', names this client_id, carries Gmail's \\Sent label, AND whose From is an
    authorized address.

    Why the label and not the header (Muse's question, Nov 11): a From header is trivially forged,
    and this mailbox is [Gmail]/All Mail, which includes RECEIVED mail - so a forged inbound message
    claiming to be Peter would otherwise have cleared an intent. The \\Sent label cannot be forged
    from outside: a message only reaches Sent by being sent THROUGH the authenticated account, so
    clearance now rests on account credentials rather than on a header anyone can type.

    No automated email of this system carries that subject, so the bot cannot clear its own intent.
    Raises on a failed search or an unconfigured account -> the caller keeps refusing."""
    return bool(subject_hits(M, cid, INTENT_CLEAR_PREFIX, senders=authorized_senders()))


def intent_verified(cid, row):
    """Durable read-back of a pre-order record. Returns (ok, where).

    Nov 11 (Peter): intent_readable() opened a FRESH IMAP connection per try and slept 5s between
    up to 3 tries, PER ORDER, because Gmail's index lags its own SMTP. The private store has no such
    lag: a contents PUT returns only on a confirmed commit, and a GET then reads the row straight
    back - measured at 0.33s against 114.2s for the Gmail registry read. So the store is tried
    first and the Gmail poll becomes the fallback.

    The RULE IS UNWEAKENED: no order is submitted until its pre-order record has been read back out
    of a durable store. What changes is which store answers, not whether one has to.

    Both stores still receive the row - send() already put it in Gmail before this is called - so
    crash recovery works whichever path bot_orders() takes on the next run: the Gmail ledger scan
    and the store read both see the intent and both latch live orders until Peter clears it.
    Fail-closed is preserved end to end: if neither store can confirm the row, this returns False
    and the caller submits nothing."""
    if registry.enabled():
        try:
            if registry.put_rows([row]):
                d = registry.load()
                if d is not None:
                    for r in d.get("orders") or []:
                        lo = r.get("live_order") or r.get("live_rest") or {}
                        if str(lo.get("client_id") or "") == str(cid) and lo.get("intent"):
                            return True, "private store"
        except Exception as ex:
            LOG.append(f"registry intent verify failed: {str(ex)[:50]}")
    return bool(intent_readable(cid)), "Gmail"


def intent_readable(cid, tries=3, wait=5):
    """Nov 11 (Peter): SMTP success is NOT storage. Confirm the intent row can actually be READ
    BACK from the registry before any order is submitted - the same discipline the Polymarket
    order path already follows ('acceptance is never proof - read the order back').

    Retries for Gmail's indexing delay. Returns False if it still cannot be read, and the caller
    then submits NOTHING. Note the deliberate asymmetry: a stored-but-not-yet-indexed intent will
    later show as unconfirmed and lock live orders until cleared, even though no order was placed.
    That is the safe direction - a refused play costs a play, an untracked order costs money."""
    for i in range(tries):
        if i:
            time.sleep(wait)
        try:
            with perf("intent read-back (Gmail login per try)"):
                M = imap_open()
            try:
                if subject_hits(M, cid, INTENT_SUBJECT_PREFIX):
                    return True
            finally:
                imap_close(M)
        except Exception:
            pass
    return False


def body_text(raw):
    msg = email.message_from_bytes(raw)
    parts = msg.walk() if msg.is_multipart() else [msg]
    for p in parts:
        if p.get_content_type() == "text/plain":
            return p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", errors="ignore")
    return ""


MUSE_DISAGREE = set()   # keys Muse killed on purpose: clear the watchdog, never placed
MANUAL_HELD = {}   # Oct 30: play key -> "duplicate"/"conflict" from Peter's manual bets on books the bot can't read


def manual_hold(lk):
    """'duplicate' / 'conflict' when Peter holds this play (or its other side) by hand, else None.

    Dec 7: the lookup was EXACT-key only. Peter's manual note spells the game "Dallas Cowboys @ Seattle Seahawks"; the
    liquidity feed (DOGS) and the 12K feed spell it "Dallas Cowboys at Seattle Seahawks". So his Cowboys +7 did NOT
    block DOGS Cowboys +6.5 (a second Cowboys bet) or 12K Seahawks -7 (the other side of his own bet); both were
    stopped today only because no book had the price. Exact first, then the same team-name match every other
    cross-lane guard already uses (same_bet): it can only ever ADD a refusal."""
    if not lk:
        return None
    if lk in MANUAL_HELD:
        return MANUAL_HELD[lk]
    for k, v in MANUAL_HELD.items():
        if same_bet(lk, k):
            return v
    return None


def _apply_manual(d, held):
    """The MANUAL_HELD accounting for ONE parsed note: the bet's own side is a duplicate, the other
    side a conflict, and no live order or resting bid goes on either.

    One shared function rather than two copies, the same reason _account_rows() is: the Gmail path
    and the registry shadow below must agree BY CONSTRUCTION. Two copies of this rule would drift
    and the comparison would then be measuring the copies, not the stores.

    The asymmetry is load-bearing. held[k] OVERWRITES, so a later note about the same side wins -
    that is how a correction takes effect. setdefault() does NOT overwrite, so an existing duplicate
    is never downgraded to a conflict by a note about the opposite side. Replay order therefore
    decides the outcome, which is why the mirror preserves Gmail's order."""
    k, ok_ = derive_key(d), opposite_key(d)
    if k:
        held[k] = "duplicate"
    if ok_:
        held.setdefault(ok_, "conflict")


def _mirror_manual_board(M):
    """Mirror the BOARD's wider manual window into the private store. Live accounting untouched.

    Nov 19 (Peter: "Make the private store the sole source for the board's manual notes. Remove
    the Gmail fallback from the board's production path.").

    WHY A SEPARATE PASS AND NOT A WIDER MANUAL_DAYS. MANUAL_DAYS bounds what read_manual() applies
    to MANUAL_HELD, and MANUAL_HELD gates live bets: widening it would change which manual
    positions block a play. That is a live-money behaviour change and this is not the task for it.
    So read_manual() above is untouched - same window, same notes, same MANUAL_HELD - and this
    does its own SEARCH over the board's window purely to write the snapshot the board reads.

    tracker_build asked a three-day store for a ten-day answer, got a truthful empty result and
    fell back to an eight-minute Gmail scan on every bets-board run, which killed the job at the
    nine-minute timeout 24 times in 25.

    Fail-closed, exactly as _mirror_manual does: any gap at all - a failed SEARCH, a failed FETCH,
    a note that did not parse - invalidates the claim instead of asserting one. An empty window is
    NOT a gap; it is a complete window that happens to hold nothing, and the board is entitled to
    know that rather than re-reading Gmail to discover it.

    Counts only in the log. Never raises: the board degrades to STALE, it does not break."""
    if not registry.enabled():
        return
    try:
        since = (datetime.now(timezone.utc)
                 - timedelta(days=registry.MANUAL_BOARD_DAYS)).strftime("%d-%b-%Y")
        typ, data = M.uid("SEARCH", None, "SUBJECT", '"Bets manual"', "SINCE", since)
        if typ != "OK":
            registry.invalidate_manual_board()
            LOG.append("manual board mirror: SEARCH failed, claim invalidated")
            return
        uids, notes, partial = (data[0].split() if data and data[0] else []), [], False
        for uid in uids:
            typ, data = M.uid("FETCH", uid, "(RFC822)")
            if typ != "OK" or not data or not data[0]:
                partial = True
                continue
            _msg = email.message_from_bytes(data[0][1])
            subj = str(email.header.make_header(email.header.decode_header(_msg.get("Subject") or "")))
            if not subj.startswith("Bets manual"):
                continue           # IMAP SUBJECT is a substring match: confirm the real prefix
            try:
                _sent_iso = email.utils.parsedate_to_datetime(_msg.get("Date")).astimezone(
                    timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                _sent_iso = ""
            for line in body_text(data[0][1]).splitlines():
                m = re.match(r"\s*MANUAL:\s*(\{.*\})\s*$", line)
                if not m:
                    continue
                try:
                    d = json.loads(m.group(1))
                except Exception:
                    partial = True   # a note that did not parse is a note not accounted for
                    continue
                # The board uses _sent as the row's `placed` date, which bounds which game a bet
                # can be on. A note without it must not be presented as a complete row.
                if not _sent_iso:
                    partial = True
                    continue
                notes.append(dict(d, _sent=_sent_iso))
        if partial:
            registry.invalidate_manual_board()
            LOG.append(f"manual board mirror: window partial, claim invalidated ({len(notes)} parsed)")
            return
        if not registry.put_manual_board(notes):
            registry.invalidate_manual_board()
            LOG.append("manual board mirror: write failed, claim invalidated")
            return
        registry.set_manual_board_complete()
        LOG.append(f"manual board mirror: {len(notes)} note(s) over {registry.MANUAL_BOARD_DAYS}d, complete")
    except Exception as ex:
        try:
            registry.invalidate_manual_board()
        except Exception:
            pass
        LOG.append(f"manual board mirror: failed ({type(ex).__name__}), claim invalidated")


def _mirror_manual(notes, partial):
    """Phase 1 (Nov 12, Peter): mirror the manual window into the private store and SHADOW-COMPARE.

    Gmail stays AUTHORITATIVE. This writes nothing to MANUAL_HELD, gates no bet, and swallows every
    failure - the Gmail result already stands by the time this runs. Its only product is the
    agreement line in the log, which is the evidence for whether the switch is ever safe to make.

    `partial` is any gap in the scan at all: a failed SEARCH, a failed FETCH, or a note that did not
    parse. A partial window proves nothing about completeness, so it invalidates the claim rather
    than asserting one - the same fail-closed rule the orders and token claims follow.

    Counts only in the log. Play keys and bet text stay out of the public Actions log."""
    if not registry.enabled():
        return
    try:
        if partial:
            registry.invalidate_manual()
            LOG.append(f"manual mirror: window partial, claim invalidated ({len(notes)} notes parsed)")
            return
        t0 = time.time()
        wrote = registry.put_manual(notes)
        if not wrote:
            registry.invalidate_manual()
            LOG.append("manual mirror: write failed, claim invalidated")
            return
        registry.set_manual_complete()
        t_write = time.time() - t0
        t1 = time.time()
        stored = registry.manual_notes()
        t_read = time.time() - t1
        if stored is None:
            LOG.append("manual mirror: store unreadable on read-back")
            return
        # Replay the snapshot through the SAME accounting, from an empty dict, and compare against a
        # fresh replay of the Gmail notes - not against the MANUAL_HELD global, which may already
        # carry entries from an earlier call in this process.
        shadow, fresh = {}, {}
        for n in stored:
            _apply_manual(n, shadow)
        for n in notes:
            _apply_manual(n, fresh)
        if shadow == fresh:
            LOG.append(f"manual mirror: AGREE ({len(notes)} notes, {len(fresh)} keys, "
                       f"write {t_write:.2f}s, read {t_read:.2f}s)")
        else:
            only_g = len(set(fresh) - set(shadow))
            only_s = len(set(shadow) - set(fresh))
            differs = len([k for k in set(fresh) & set(shadow) if fresh[k] != shadow[k]])
            LOG.append(f"manual mirror: DIVERGE (gmail {len(notes)} notes/{len(fresh)} keys, "
                       f"store {len(stored)} notes/{len(shadow)} keys; gmail-only {only_g}, "
                       f"store-only {only_s}, state differs {differs})")
            registry.invalidate_manual()   # a snapshot that does not reproduce Gmail is not complete
    except Exception as e_:
        LOG.append(f"manual mirror failed: {str(e_)[:60]}")


def read_manual(M):
    """Peter's manual bets on books with no read path (Hard Rock), logged as private 'Bets manual:' notes in the Bets
    inbox (last registry.MANUAL_DAYS days, 5 since Dec 6). Body lines: MANUAL: {"sport": "NBA", "game": "Away @ Home", "bet": "Under 225.5 (-110)", "book": "Hard Rock"}
    (bet text in the feed's format WITH the price: "Team +3.5 (-110)", "Team ML (+130)", "Under 225.5 (-110)")
    Same side -> duplicate, other side -> conflict: no live order or resting bid on either."""
    # Nov 11: this was gsearch(M, 'subject:"Bets manual" newer_than:3d') and it cost 202.0s - 50.7%
    # of the whole run, the single largest item in PERF - to read about eight tiny notes.
    #
    # gsearch() does query.replace('"', ''), which STRIPS THE PHRASE QUOTES. Gmail then read
    # `subject:Bets manual newer_than:3d` as "subject contains Bets" AND "the message contains
    # manual anywhere" - so it matched every Bets LIVE:/signal:/watchdog: email of the last three
    # days that happens to use the word (the run emails say "MANUAL ONLY" and "manual bets"), and
    # then fetched each one whole, 38KB ledgers included. Megabytes, to find eight one-line notes.
    #
    # Now an IMAP SUBJECT + SINCE search with a real header re-check, which is the pattern
    # bot_orders() already uses for exactly this reason: IMAP SUBJECT is a substring match, so the
    # header prefix is confirmed before the body is trusted (reading dry-run mail as live was a real
    # bug on Oct 27).
    since = (datetime.now(timezone.utc) - timedelta(days=registry.MANUAL_DAYS)).strftime("%d-%b-%Y")
    typ, data = M.uid("SEARCH", None, "SUBJECT", '"Bets manual"', "SINCE", since)
    search_ok = (typ == "OK")
    notes = []   # Nov 12: the parsed notes, in Gmail's order, for the Phase-1 registry mirror below
    uids = (data[0].split() if search_ok and data and data[0] else [])
    partial = not search_ok   # any gap means the window was NOT fully read: assert no completeness
    for uid in uids:
        typ, data = M.uid("FETCH", uid, "(RFC822)")
        if typ != "OK" or not data or not data[0]:
            partial = True
            continue
        _msg = email.message_from_bytes(data[0][1])
        subj = str(email.header.make_header(email.header.decode_header(_msg.get("Subject") or "")))
        if not subj.startswith("Bets manual"):
            continue   # substring match: only Peter's own manual-bet notes count
        # Nov 12 (Peter, "move anything you need away from gmail"): capture WHEN the note was sent
        # and carry it on the note itself. tracker_build uses it as the manual row's `placed` date -
        # "when the note was sent = when the bet was placed (bounds which game it can be on)" - and
        # the registry mirror stored only the raw MANUAL: json, so a tracker reading the store
        # instead of Gmail would have silently dropped that date from every manual row. The message
        # is already fetched whole here for the Subject re-check, so this costs nothing.
        try:
            _sent_iso = email.utils.parsedate_to_datetime(_msg.get("Date")).astimezone(
                timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            _sent_iso = ""
        for line in body_text(data[0][1]).splitlines():
            m = re.match(r"\s*MANUAL:\s*(\{.*\})\s*$", line)
            if not m:
                continue
            try:
                d = json.loads(m.group(1))
            except Exception:
                LOG.append("unreadable MANUAL line")
                partial = True   # a note that did not parse is a note not accounted for
                continue
            if _sent_iso:
                d = dict(d, _sent=_sent_iso)   # inert for _apply_manual; read by tracker_build
            notes.append(d)
    import manual_over                             # Dec 30 (Peter): a game that is over never blocks a new play
    for d in manual_over.live_notes(notes):
        _apply_manual(d, MANUAL_HELD)
    _mirror_manual(notes, partial)
    _mirror_manual_board(M)
    # Nov 12 (Peter): the caller must be able to tell a fully-read window from a gap. `partial` is
    # already the honest answer - a failed SEARCH, a failed FETCH or a note that did not parse - and
    # it was being thrown away, which is how an unreadable window became "no manual holds".
    return not partial


MANUAL = {"ok": None, "src": ""}   # None = not resolved yet. False = NO USABLE WINDOW -> refuse.


def manual_holds(M):
    """Resolve Peter's manual holds, private store FIRST, Gmail as the fallback. Idempotent.

    Nov 12 (Peter: "switch manual holds and duplicate protection to the private registry as the
    authoritative source" / "if registry state is missing, stale, unreadable or inconsistent, FAIL
    CLOSED. Never assume there are no manual holds").

    Earned, not assumed: the store was shadow-compared on every pass by _mirror_manual(), and then
    reconciled against the REAL Gmail window by manual_reconcile.py - 15 notes, 16 holds on both
    sides, zero gmail-only keys, zero store-only keys, zero differing states, with the store
    claiming completeness. ADD, EDIT and DELETE are covered by test_manual_crud.py against the real
    put_manual/_commit/load paths, DELETE because the snapshot is deliberately not an upsert and an
    upsert would make a cleared hold immortal.

    THE FAILURE THIS CLOSES, which predates the switch: read_manual() swallowed its own `partial`
    and main() caught the exception with LOG.append("manual-bet notes unreadable"). Either way
    MANUAL_HELD stayed EMPTY, and an empty MANUAL_HELD is indistinguishable from "Peter has no
    manual bets" - so a failed Gmail SEARCH silently permitted a duplicate of a bet he had already
    placed on a book the bot cannot read. MANUAL["ok"] is False until a window is fully read, and
    live_guards() refuses while it is.

    Order matters: the store answers without dialling Gmail, so the common path costs ~0.3s instead
    of ~28s. Gmail is still consulted whenever the store cannot prove completeness, and Gmail is
    always complete - so this is faster in the common case and identical in the uncommon one."""
    if MANUAL["ok"] is not None:
        return MANUAL["ok"]
    MANUAL_HELD.clear()
    try:
        if registry.enabled() and registry.manual_complete():
            stored = registry.manual_notes()
            if stored is not None:                 # None = unreadable, NEVER an empty window
                import manual_over                 # Dec 30 (Peter): a game that is over never blocks a new play
                live = manual_over.live_notes(stored)
                for n in live:
                    _apply_manual(n, MANUAL_HELD)
                MANUAL.update(ok=True, src="store")
                LOG.append(f"manual holds: store ({len(stored)} notes, {len(MANUAL_HELD)} keys, {len(stored) - len(live)} on finished games)")
                return True
    except Exception as ex:
        LOG.append(f"manual holds: store unusable ({str(ex)[:40]}) - falling back to Gmail")
    try:
        MANUAL_HELD.clear()                        # a half-applied store read must not survive
        full = read_manual(M)
        MANUAL.update(ok=bool(full), src="gmail")
        LOG.append(f"manual holds: gmail ({len(MANUAL_HELD)} keys, "
                   f"{'complete' if full else 'PARTIAL - refusing'})")
        return bool(full)
    except Exception as ex:
        MANUAL_HELD.clear()
        MANUAL.update(ok=False, src="none")
        LOG.append(f"manual holds: UNREADABLE both ways ({str(ex)[:40]}) - refusing")
        return False


def read_verdicts(M):
    plays = []
    for uid in gsearch(M, "subject:AUTO-PLACE VERDICTS -subject:TEST newer_than:2d"):   # Muse's verdicts only, never tests
        typ, data = M.uid("FETCH", uid, "(RFC822)")
        if typ != "OK" or not data or not data[0]:
            continue
        txt = body_text(data[0][1])
        if txt.lstrip().upper().startswith("TEST"):
            continue   # TEST in the body's first word also counts: a test email never feeds live
        try:
            vt = email.utils.parsedate_to_datetime(email.message_from_bytes(data[0][1]).get("Date")).astimezone(timezone.utc)
            vts = vt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            vts = None
        arr, dec = None, json.JSONDecoder()
        for line in txt.splitlines():   # Muse's deliberate kills: DISAGREE: {"sport":..,"game":..,"bet":..} (watchdog only)
            m = re.match(r"\s*DISAGREE:\s*(\{.*\})\s*$", line)
            if m:
                try:
                    d = json.loads(m.group(1))
                    MUSE_DISAGREE.update(k for k in (d.get("play_key"), derive_key(d)) if k)
                except Exception:
                    LOG.append("unreadable DISAGREE line")
        empty = False
        for m in re.finditer(r"\[", txt):   # tolerate plain text before/after the JSON array
            try:
                cand, _ = dec.raw_decode(txt[m.start():])
            except Exception:
                continue
            if isinstance(cand, list) and cand and isinstance(cand[0], dict):
                arr = cand
                break
            if cand == []:
                empty = True
        if arr is None:
            if not empty:
                LOG.append("verdict email with unreadable JSON")
            continue
        for p in arr if isinstance(arr, list) else []:
            if not isinstance(p, dict) or str(p.get("play_key") or "").upper().startswith("TEST"):
                continue
            if p.get("verdict") is not None and str(p.get("verdict")).strip().upper() != "AGREE":
                MUSE_DISAGREE.update(k for k in (p.get("play_key"), derive_key(p)) if k)   # never a bet
                continue
            if p.get("play_key") or derive_key(p):
                plays.append(dict(p, play_key=p.get("play_key") or derive_key(p), verdict_utc=vts))
    seen, out = set(), []
    for p in plays:   # one play per game+side, whatever key it arrived with (spread and ML on a team = one play)
        keys = {p["play_key"], derive_key(p) or p["play_key"]}
        if not keys & seen:
            seen |= keys
            out.append(p)
    return out


def rule_plays(now):
    """New alerts from alerts.json (the checkout is the latest feed) with the coded AGREE decision attached."""
    try:
        with open("alerts.json") as f:
            feed = json.load(f).get("alerts") or []
    except Exception as ex:
        LOG.append(f"alerts.json unreadable: {str(ex)[:60]}")
        return []
    out = []
    for a in feed:
        try:
            t = datetime.fromisoformat((a.get("alert_utc") or "").replace("Z", "+00:00"))
            st = datetime.fromisoformat(a["start_utc"].replace("Z", "+00:00"))
        except Exception:
            continue
        if t < now - timedelta(hours=RULES_LOOKBACK_H) or st <= now or not a.get("sent_to_phone"):
            continue   # gate 1 (not sent = log only, no verdict) is applied here, so muted alerts add no email noise
        p = {"sport": a.get("sport"), "game": a.get("game"), "bet": a.get("bet"), "start_utc": a.get("start_utc"),
             "late": a.get("late"), "source": "rules", "alert_utc": a.get("alert_utc"), "rules": agree_rules.decide(a)}
        k = derive_key(p)
        if not k:
            continue
        out.append(dict(p, play_key="rule|" + k))
    return out


BOARD_LIVE = (os.environ.get("EXEC_BOARD_LIVE") or "off").strip().lower() == "on"   # Lane 3 money switch (repo variable)
BOARD_CONFIRM_MIN = 15   # Lane 3: a PLAY call must still be PLAY 15 min after it posted (the board's gettable-price basis)


# ---------------------------------------------------------------- Board V4 gate (Peter, 17 Nov 2026)
# V4 = Board V3 exactly, plus ONE gate: a genuinely independent second book confirmed the same game, market, side and
# line AT ALERT TIME (liquidity_monitor writes rule_met / second_book / depth_by_book once, when the alert is created,
# which is before the 15-minute persistence check; nothing updates them later). OFF by default. Peter flips the repo
# variable EXEC_BOARD_V4; Claude cannot. With it off, selection and orders are byte-for-byte V3 and the evidence is
# only logged (shadow). With it on, a play that fails is still evaluated and logged as the V3 shadow signal but can
# never produce an order: same play key, same lane, same caps, so V3 and V4 cannot both bet one signal.
BOARD_V4 = (os.environ.get("EXEC_BOARD_V4") or "off").strip().lower() == "on"
BOARD_V4_BOOKS = ("kalshi", "novig", "prophetx", "polymarket", "polymarket_us")   # Polymarket Global may confirm (Peter)
BOARD_V4_MIN = 10000.0   # same bar as liquidity_monitor.SECOND_MIN


def board_v4(x):
    """(ok, why, evidence) from the liquidity alert's OWN alert-time fields. Fail closed on anything missing, loose or
    inconsistent: no second-book data, a book equal to the trigger, unknown book, size under $10k, not the heavier
    side, no price, or a second-book label that does not carry the alert's exact line."""
    if not isinstance(x, dict):
        return False, "no source alert", None
    if x.get("rule_met") is not True or x.get("second_book_status") != "ok":
        return False, f"no second-book confirmation at alert time (status {x.get('second_book_status') or 'missing'})", None
    sb, dbb, line = x.get("second_book"), x.get("depth_by_book"), x.get("line")
    if not isinstance(sb, list) or not sb or not isinstance(dbb, dict) or line is None:
        return False, "second-book evidence missing", None
    trig = str(x.get("book") or "").strip().lower()
    bad = []
    for b in sb:
        bk = str(b or "").strip().lower()
        d = dbb.get(b)
        if not trig or bk == trig or bk not in BOARD_V4_BOOKS:
            bad.append(f"{bk or '?'}: not an independent known book")
            continue
        if not isinstance(d, dict):
            bad.append(f"{bk}: no evidence row")
            continue
        try:
            size, price = float(d.get("this_side")), float(d.get("price"))
            nums = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", str(d.get("label") or ""))]
            same_line = any(abs(v - float(line)) < 1e-9 for v in nums)
        except (TypeError, ValueError):
            bad.append(f"{bk}: evidence unreadable")
            continue
        if size < BOARD_V4_MIN or d.get("heavier_side") is not True or not 0 < price < 1 or not same_line:
            bad.append(f"{bk}: size {size:.0f}, heavier {d.get('heavier_side')}, same line {same_line}")
            continue
        return True, None, {"book": bk, "size": round(size), "price": price, "label": str(d.get("label"))[:60],
                            "line": line, "alerted_utc": x.get("alerted_utc"), "trigger": trig}
    return False, "second book failed verification (" + "; ".join(bad)[:120] + ")", None


# ---------------------------------------------------------------- Board after-fee floor (Peter, 17 Nov, Option 1)
# A board alert's price is the TRIGGER VENUE'S RAW SCREEN PRICE, but board_plays has always handed it to the
# executor in a field called price_after_fee. The executor then demands the alert number or better AFTER fees, so a
# Kalshi-triggered call at a raw -104 required -104 after fees - a standard Kalshi itself cannot meet, because its
# own fee turns that same 51c cost into -112. Novig gives up nothing and ProphetX two cents, which is why those two
# took every fill. The error made the bot STRICTER than intended, never looser, so it cost plays rather than money.
#
# BOARD_FEE_BASIS converts the alert to the trigger venue's TRUE after-fee equivalent, so every venue is compared on
# the same basis. OFF by default: it can admit orders the old floor refused, and Peter approves that before it runs.
# The zero-tolerance rule is unchanged - it is applied to the corrected number instead of the mislabelled one.
BOARD_FEE_BASIS = (os.environ.get("EXEC_BOARD_FEE_BASIS") or "off").strip().lower() == "on"


def board_after_fee_floor(x):
    """(floor_american, detail) for a board alert: its RAW cost re-priced at the TRIGGER venue's own fee, which is
    what every candidate venue is already measured on. Returns (None, why) when it cannot be computed, and the
    caller then keeps the raw number - fail closed to the stricter floor, never to a looser one.

    No double counting: the input is x["price"], the venue's raw 0-1 COST, never a number a fee has touched.
    board_build.after_fee_dec is the one fee model, the same one the board's own pages price with."""
    try:
        import board_build as bb
        cost, book = x.get("price"), str(x.get("book") or "").strip().lower()
        if cost is None or not book:
            return None, "no cost or book on the alert"
        # Fail closed on a venue with no fee branch. after_fee_dec returns the ZERO-FEE price for a name it does
        # not know, which would quietly become a floor as loose as the raw number for an unknown book - the same
        # silent-drop shape CLAUDE.md warns about. Only venues whose fee we actually model may set the floor.
        if book not in TRIGGER_BOOK:
            return None, f"{book} has no modelled fee - keeping the raw floor"
        # Nov 18 (Peter, activation blocker 1): the floor is held at Polymarket US's STRICTEST basis.
        # This floor moves opposite to the gate - a bigger fee makes the after-fee price worse, which
        # puts the floor LOWER and admits prices the old floor refused. Activating the Nov 14 schedule
        # would have moved this floor from -111 to -114 on a 0.51 cost while BOARD_FEE_BASIS is ON in
        # production, which is the correction creating a bet. Economics still use the accurate rate;
        # only this floor is pinned. Every other venue is unaffected (coef stays None).
        fc = pf.floor_coef() if TRIGGER_BOOK.get(book) == "polymarket_us" else None
        dec = bb.after_fee_dec(book, float(cost), x.get("league"), coef=fc, when="2026-11-30")   # Dec 31: the floor stays on the pre-Dec fees it was approved on - today's bigger fee would only LOWER it. Economics use today's.
        if not dec or dec <= 1:
            return None, f"no after-fee price for {book}"
        import clv_ledger as _cl
        am = _cl.dec_to_am(dec)
        if am is None:
            return None, "after-fee price does not convert"
        return am, f"{book} raw cost {float(cost):.4f} -> after fee {am:+d}"
    except Exception as ex:
        return None, f"{type(ex).__name__}: {str(ex)[:40]}"


def board_v4_strength(x):
    """LOGGING ONLY (Peter, 17 Nov 2026). Never read by any gate. One record per other book the alert stored evidence
    for: exchange, league, market, dollar size, that exchange's trailing normal for the league and market
    (liquidity_monitor norm_by_book, written at alert time), ratio = size / normal, NEW / RESTING / UNKNOWN money, and
    whether the proposed 1x and 2x normalized gates (never below the $10k floor) would have passed. Missing data is
    None / UNKNOWN, never guessed: the alert stores freshness only as 'any confirming book was fresh', so NEW is
    stated only when there is exactly one confirming book."""
    out = []
    try:
        if not isinstance(x, dict) or not isinstance(x.get("depth_by_book"), dict):
            return out
        trig = str(x.get("book") or "").strip().lower()
        sb = [str(b or "").strip().lower() for b in (x.get("second_book") or [])] if isinstance(x.get("second_book"), list) else []
        fresh, nb = x.get("second_book_fresh"), x.get("norm_by_book") if isinstance(x.get("norm_by_book"), dict) else {}
        for b, d in x["depth_by_book"].items():
            bk = str(b or "").strip().lower()
            if bk == trig or not isinstance(d, dict):
                continue
            try:
                size = float(d.get("this_side"))
            except (TypeError, ValueError):
                size = None
            try:
                normal = float((nb.get(b) or {}).get("normal"))
                normal = normal if normal > 0 else None
            except (TypeError, ValueError):
                normal = None
            ratio = round(size / normal, 2) if size is not None and normal else None
            if bk not in sb or not isinstance(fresh, bool):
                money = "UNKNOWN"
            elif fresh is False:
                money = "RESTING"
            else:
                money = "NEW" if len(sb) == 1 else "UNKNOWN"
            gate = (lambda k: None if size is None or normal is None else bool(size >= max(BOARD_V4_MIN, k * normal)))
            out.append({"book": bk, "league": x.get("league"), "market": x.get("market"), "confirming": bk in sb,
                        "size": round(size) if size is not None else None, "normal": round(normal) if normal else None,
                        "ratio": ratio, "money": money, "pass_1x": gate(1), "pass_2x": gate(2)})
    except Exception:
        return out   # logging must never break a run
    return out


def board_plays(now):
    """Nov 3 (Peter 2:01 PM "ok build"; rulebook v5 Lane 3): board PLAY calls (NBA totals, overs and unders) that
    survive: money not pulled, price not moved toward the side, still PLAY >= 15 min after posting, game not started.
    Same downstream path as every play: books checked, line floor, caps, stacking, positions, live guards. Places money
    only when EXEC_BOARD_LIVE is "on" AND live is on; otherwise a dry-run WOULD PLACE.

    LABEL CORRECTION, Nov 6 (Peter). This read "Bets Board v2 PLAY calls" and stamped every row it emitted
    "board v2 PLAY (Lane 3)". It never selected on v2. It filters on r["tag"], and score() leaves the V3
    tag there (v2 is kept in r["v2"], v1 in r["v1"]), so the shadow has been driven by the v3 rule - NBA
    total, 4h+ lead, money still there, one play per game, nightly cap 5 - which applies no money,
    confirmation, sharp-agreement or fights test. Rows now carry the version that actually produced them
    plus what v2 and v1 said, so the shadow record reads honestly. Selection, sizing, alerts and orders
    are UNCHANGED by this correction.

    Dedup caveat, same date: derive_key() still keys on the raw game STRING, not event_id.py's canonical
    event. So two books naming one game differently ("Cavaliers vs. Thunder" / "Cleveland vs Oklahoma
    City") are still two keys here, while two different lines on one game-string collapse into one. Not
    changed in this commit - it alters selection, which needs Peter's approval."""
    try:
        import board_build as bb
        _, rows, _ = bb.build(upcoming=True)
    except Exception as ex:
        LOG.append(f"board unreadable: {str(ex)[:60]}")
        return []
    out, seen = [], set()
    for r in sorted(rows, key=lambda r: r["at"]):
        x = r["x"]
        if r.get("tag") != "PLAY" or r.get("status") != "still there" or x.get("pulled") or x.get("artifact"):
            continue
        if (x.get("league") or "") != "NBA" or x.get("market") != "total":
            continue
        st = iso_t(x.get("start_utc"))
        if not st or st <= now or not r.get("at") or now - r["at"] < timedelta(minutes=BOARD_CONFIRM_MIN):
            continue
        sd, ln, am = x.get("side"), x.get("line"), x.get("price_american")
        if sd not in ("OVER", "UNDER") or ln is None or am is None:
            continue
        _bf, _bfw = board_after_fee_floor(x)
        p = {"sport": "NBA", "game": x.get("game") or "", "bet": f"{'Over' if sd == 'OVER' else 'Under'} {float(ln):g} ({int(am):+d})",
             "start_utc": x.get("start_utc"), "late": False, "source": "board", "alert_utc": x.get("alerted_utc"),
             "rules": {"verdict": "AGREE", "gate": None,
                       # Nov 6: the version that actually produced this row, not "v2" as it used to say.
                       "reason": f"board v3 PLAY (Lane 3) [v2={r.get('v2')}, v1={r.get('v1')}]"},
             "board_v4": dict(zip(("ok", "why", "evidence"), board_v4(x)), strength=board_v4_strength(x)),   # Nov 17: logged always; a gate only when EXEC_BOARD_V4 is on
             "board_entry": {"alert_utc": x.get("alerted_utc"), "book_key": x.get("book"),
                             "price_after_fee": (_bf if (BOARD_FEE_BASIS and _bf is not None) else am),
                             "alert_price_raw": am, "fee_basis": _bfw,   # audit: both numbers on every row
                             "fee_basis_on": BOARD_FEE_BASIS,
                             "point": ln, "sport": "NBA", "bet": None}}
        k = derive_key(p)
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(dict(p, play_key="board|" + k))
    return out


# ---------------------------------------------------------------- R1 live lane (Peter, 11 Nov)
R1_LIVE = (os.environ.get("EXEC_R1_LIVE") or "off").strip().lower() == "on"   # R1 money switch (repo variable; Peter flips it)
R1_UNIT = 200.0   # Peter, 11 Nov: own $200 unit, Lane 1 stays at $300. Same to-win (minus) / risk (plus) rule.
R1_DAILY_RISK = float(os.environ.get("EXEC_R1_DAILY_RISK", "") or "2000")   # Nov 11 (Peter): 1500 -> 2000   # its own daily limit ON TOP of the global stop
R1_MAX_PLAYS = int(os.environ.get("EXEC_R1_MAX_PLAYS", "") or "10")
R1 = {"risk": 0.0, "keys": set(), "known": False}
# Dec 24 (Peter: "size is to win 200 if - and risk 200 if +", "10 max plays"): the MISPRICE bot. Its orders are built and sent by
# misprice_live.py (own workflow, Novig only), never by this file; the numbers live here with every other lane's.
MISPRICE_LIVE = (os.environ.get("EXEC_MISPRICE_LIVE") or "off").strip().lower() == "on"   # money switch (repo variable; Peter flips it)
MISPRICE_UNIT = 250.0     # Dec 27 (Peter: "Change all bot plays to risk 250."): every play RISKS $250, minus or plus money (was to win 200 / risk 200)
MISPRICE_DAILY_RISK = float(os.environ.get("EXEC_MISPRICE_DAILY_RISK", "") or "2600")   # 10 plays at -130
MISPRICE_MAX_PLAYS = int(os.environ.get("EXEC_MISPRICE_MAX_PLAYS", "") or "10")


def r1_plays(now):
    """R1 (non-Top-25 college, ProphetX-priced, spreads + totals unders, 4h+, not late, -119 or better, not
    Matchbook-only): read straight from alerts.json, because these alerts are MUTED on the phone (sent_to_phone is
    False) and rule_plays skips muted alerts. FIRST alert per game+market+side only: a repeat never bets. Same
    downstream path as every play: books checked, line floor (the alert's own line), caps, stacking, positions,
    live guards. Places money only when EXEC_R1_LIVE is "on" AND live is on; otherwise a dry-run WOULD PLACE."""
    try:
        with open("alerts.json") as f:
            feed = json.load(f).get("alerts") or []
    except Exception as ex:
        LOG.append(f"alerts.json unreadable (r1): {str(ex)[:60]}")
        return []
    out, seen = [], set()
    for a in sorted(feed, key=lambda a: a.get("alert_utc") or ""):
        ok, _ = agree_rules.r1(a)
        if not ok:
            continue
        t, st = iso_t(a.get("alert_utc")), iso_t(a.get("start_utc"))
        if not t or not st or t < now - timedelta(hours=RULES_LOOKBACK_H) or st <= now:
            continue
        p = {"sport": a.get("sport"), "game": a.get("game"), "bet": a.get("bet"), "start_utc": a.get("start_utc"),
             "late": False, "source": "r1", "alert_utc": a.get("alert_utc"),
             "rules": {"verdict": "AGREE", "gate": None, "reason": "R1 (non-Top-25 college, ProphetX-priced)"},
             "r1_entry": a}
        k = derive_key(p)
        if not k or k in seen:
            continue   # first alert only
        seen.add(k)
        out.append(dict(p, play_key="r1|" + k))
    return out


# ---------------------------------------------------------------- NCS lane: NCAAB spreads (Peter, 22 Nov)
# Peter, Nov 22: "Do it. Let's see if it beats r1."
#
# WHY THIS LANE EXISTS. Spreads are DEAD on the Bets Board - killed by Peter on Oct 27 when the
# liquidity spread population read 191 resulted, -32.15u (-0.17/play), negative in every time block
# and every lead window. That kill was correct on the data it had. NCAAB basketball had not started:
# the FIRST NCAAB spread print in the feed is Nov 5, and 48 of the 64 are from Nov 14 on. So the
# category the kill closed never contained this one.
#
# What it reads now, over the whole month in board/calls.json and the liquidity feeds:
#   outcomes  36-26, +7.30u, +0.118/play, 95% [-0.121, +0.357]  - NOT distinguishable from zero
#   CLV       +1.34c vs the board close, 95% [+0.50, +2.19], beat close 40/64 (62%)
#   CLV 4h+   +2.33c (n24), beat close 18/24 (75%)              - the board's own PLAY lead condition
# Of twelve league x market categories on the board, exactly two have a CLV interval clear of zero:
# NBA totals (the existing Board lane) and this one. The outcome record does NOT support the lane on
# its own; the PRICE record is what does, which is Peter's standing order of evidence - CLV leads.
#
# KALSHI ONLY, and not for performance. The four Novig rows in the feed are MALFORMED for this
# purpose: `side` is a pre-formatted string ("UVA -3.5 (-3.5)") rather than a team, with the line
# sitting where a price belongs. A bet string cannot be built from them safely. Kalshi's 60 rows are
# well-formed, and the sign of `line` carries the side:
#     line +23.5, label "NOT Boston College wins by over 23.5 points" -> NJIT +23.5
#     line  -6.5, label "St. Thomas wins by over 6.5 points"          -> St. Thomas -6.5
# so the bet is f"{side} {line:+g}". test_ncs_lane.py asserts that reading against every row in the
# feed, because getting the sign backwards here places the opposite bet.
#
# Its own switch, unit, cap and daily limit, so it can never consume R1's or Board's budget. Ships
# OFF: with EXEC_NCS_LIVE unset this selects and logs WOULD PLACE and places nothing.
NCS_LIVE = (os.environ.get("EXEC_NCS_LIVE") or "off").strip().lower() == "on"   # money switch (repo variable; Peter flips it)
NCS_UNIT = 200.0            # same basis as R1 and the Board pilot; Lane 1's $300 is untouched
NCS_DAILY_RISK = float(os.environ.get("EXEC_NCS_DAILY_RISK", "") or "1000")   # half R1's, until it has a forward record
NCS_MAX_PLAYS = int(os.environ.get("EXEC_NCS_MAX_PLAYS", "") or "5")
NCS_MIN_LEAD = 240          # minutes: the 4h+ condition the board's v3 PLAY rule already uses
NCS_BOOK = "kalshi"
NCS = {"risk": 0.0, "keys": set(), "known": False}

# ---------------------------------------------------------------- 12K (NFL 12K, 4-48h lead since Dec 6)
# Dec 6, 2026 (Peter, relayed by Muse: "We need to add 24-48 back... too small", "We need to add that in too"; then
# to Claude, "Add both"): the auto-place band widens from 12-24h to 4-48h - the 4-12h, 12-24h and 24-48h bands
# combined. Trigger, first-side rule, sizing and caps UNCHANGED. Under 4h stays OUT (the 1-4h backtest cell was the
# one negative cell, -0.142/play n12) and 48h+ has no prints. Every play carries k12_band so each band is graded on
# its own. Basis noted at the ruling: backtest 4-12h +0.340 n21, 12-24h +0.338 n47, 24-48h +0.021 n8; forward 12-24h
# +0.443 n11, 24h+ -0.292 n14 (flagged to Peter before he ruled; his call).
# Peter's decision, 28 Nov 2026, relayed as a written spec: make the 12K 12K subset a live bot
# lane. SCOPE is exactly that subset - NFL 12K spread plays, first side only, whose FIRST qualifying
# print falls 12-24h before the start. Every other 12K print stays alert-only/manual, and the paper
# forward cohorts (all / 4-24h / 12-24h) continue unchanged. This overrides the Nov 26 frozen-test
# "no live activation" clause FOR THIS SUBSET ONLY, by Peter's direct decision; the rest of that
# test stands.
#
# SHIPS OFF, and Peter's instruction when he commissioned the build was "build it but don't turn it
# on". With EXEC_12K_LIVE unset this selects, prices and logs WOULD PLACE and places nothing. The
# switch is a repo variable, which Claude cannot write - Peter flips it.
#
# RESTS, at the alert number. Built take-only first, from the spec's "one attempt per book"; Peter
# then asked for both lanes "running the right way with resting bids at the alert number" (28 Nov),
# so "12k" is registered in rest_bid's _REST_LANE_GATES with its own gate. Nothing about the PRICE
# changes or needed to: rest_bid rests at the alert's own after-fee number with no tolerance added,
# which is already this lane's price gate ("the alert line's after-fee price or better, never
# worse"). Resting inherits every protection the other lanes get there - Novig and Kalshi only with
# Polymarket US blocked, strict venue revalidation before pricing, T-30 expiry, the shared unit
# ledger on the resting leg, the separate |rest duplicate claim, and this lane's own daily cap and
# play maximum through k12_gate.
#
# THE TRIGGER IS SETTLED. Peter supplied the registered definition on 28 Nov - $12k+ of per-book
# `this_side` depth on EACH of Kalshi, Novig and ProphetX, read from ONE moneyline entry - and the
# acceptance case (Detroit: 3,774,670 / 61,428 / 39,131) is asserted in test_12k_lane. An earlier
# version of this block said the trigger was unconfirmed and warned against flipping the switch;
# that was true for about an hour and is kept nowhere, because a stale warning under a live-money
# switch is worse than none.
#
# CAPS, Peter 28 Nov: $1,200 a day, 5 plays. He left the play maximum at 5. Worth his attention
# rather than mine: one replayed pass produced 46 qualifying plays, so on a full NFL card both caps
# bind hard and the lane takes the first five by alert time.
# Dec 11, 2026 4:28 PM (Peter: "PAUSE 12K"): the original 12K strategy is paused IN CODE, whatever EXEC_12K_LIVE says, so
# no new 12K order is placed. It stays paused until 12K v2 replaces it (approved 4:26 PM, after its verification gates).
# EXEC_12K_PAUSED=off is only for the test suite and for v2's activation commit.
# Dec 12 (Peter: "Once Muse verifies, proceed with both leagues as configured" - Muse VERIFIED): 12K v2 is ACTIVE. The
# ORIGINAL 12K stays disabled: with EXEC_12K_V2=off the lane defaults to PAUSED, so it can never run again by accident.
_K12_V2_ENV = (os.environ.get("EXEC_12K_V2") or "on").strip().lower() != "off"
K12_PAUSED = (os.environ.get("EXEC_12K_PAUSED") or ("off" if _K12_V2_ENV else "on")).strip().lower() != "off"
K12_LIVE = ((os.environ.get("EXEC_12K_LIVE") or "off").strip().lower() == "on") and not K12_PAUSED   # money switch
K12_UNIT = 200.0           # Peter, 28 Nov: "to win 200" - to win $200 at minus, risk $200 at plus,
                            # which is live_stake(shown, 200.0), the same basis as R1, NCS and Board.
# ------------------------------------------------------------------ 12K v2 (Peter, FINAL APPROVAL Dec 11 2026 4:26 PM)
# Replaces the original 12K strategy (spread print / Pinnacle-fair path), which stays OFF:
#   trigger  NFL moneyline print, this-side money >= the tier bar on EACH of Kalshi, Novig and ProphetX, first qualifying
#            print per game, first side only, 4-48h before kickoff (unchanged first-print / band / side rules)
#   tiers    T1 $25k on each book (Kalshi always clears) to win $100; T2 each book's NFL median (Kalshi 3.30M, Novig
#            124k, ProphetX 46k) to win $200; T3 each book's top quarter (4.88M / 227k / 89k) to win $300 - the highest
#            tier the FIRST qualifying print reaches sets the size; never added to later.
#            If the tier gradient fails verification: EXEC_12K_V2_FLAT=on -> every tier to win $100 (his fallback).
#   bet      the money's side on PINNACLE'S MAIN SPREAD at that moment, that exact line (never a spread print)
#   legs     50/50: TAKE half at the best after-fee exchange price, never more than K12_V2_TAKE_TOL_CENTS worse than
#            Pinnacle fair (10c kept 86 of 87 backtest takes); REST half as a bid at Pinnacle fair or better
#            (Novig / Kalshi) until 30 min before kickoff. One position per game; the two legs are its halves.
#   caps     6 games and $1,000 total risk per day INCLUDING outstanding orders; pause at $1,000 cumulative loss
#            (k12v2_pnl.json in the private registry, written by k12v2_pnl.py; unreadable or stale = refuse).
K12_V2 = (os.environ.get("EXEC_12K_V2") or "on").strip().lower() != "off"
K12_V2_START = "2026-12-11"
# Dec 11 5:01 PM - verification gate 1 FAILED for the tier gradient: at the moment v2 bets (the first print), money at
# the tier-2 / tier-3 bars did no better than tier 1 (7 first prints, +13.0% vs +13.7%); the bigger-money edge came
# from LATER prints, which v2 never adds to. Peter's rule for that case: "launch flat at $100 instead". Tiers are
# still recorded on every play, so the gradient keeps being measured.
K12_V2_FLAT = (os.environ.get("EXEC_12K_V2_FLAT") or "on").strip().lower() == "on"
K12_V2_TAKE_TOL_CENTS = int(os.environ.get("EXEC_12K_V2_TAKE_TOL", "") or "10")
# Dec 12 - REST ONLY (Peter, 5:45-5:46 AM: "Add to it, and drop the take leg" -> "Ok add it"). ON by default: no take
# leg - the whole $100-to-win unit rests at Pinnacle fair (Novig / Kalshi, expires T-30), the daily cap is charged the
# full resting risk up front, every other v2 rule unchanged. The LANE STAYS PAUSED (K12_PAUSED) until Peter says GO.
K12_V2_REST_ONLY = (os.environ.get("EXEC_12K_V2_REST_ONLY") or "on").strip().lower() == "on"
# Dec 12, 7:05 AM (Peter): NFL gets take execution back, NHL stays resting-only. NFL v2 = TAKE the whole $100-to-win unit
# at Pinnacle fair or better AFTER FEES (zero tolerance); whatever the take did not fill RESTS at fair or better - the
# lane's remainder logic, so take + rest never exceeds the unit and an unknown (runner) fill rests nothing. One position
# per game; the take and resting legs are separate ledger legs (live_order / live_rest) and graded separately.
#   take_then_rest (default) | rest_only | split (the Dec 11 50/50, 10c tolerance)
K12_V2_NFL_MODE = (os.environ.get("EXEC_12K_V2_NFL_MODE") or "take_then_rest").strip().lower()
# Dec 12, 10:29 AM (Peter: "Give nfl 1 cent", after the fair / -1c / -2c bid test: NFL fills 34 -> 43, +41.5% -> +41.6%,
# +14.3u -> +18.7u; NHL got worse and stays at fair). NFL 12K v2 RESTING bids go 1 cent worse than Pinnacle fair
# (probability + 0.01). The TAKE stays at fair or better; NHL stays at fair. The stake is still sized at fair, so the
# position never exceeds what the cap was charged (at minus money the to-win comes out a dollar or two under $100).
# Dec 14 (Peter, "Do it" - 12K v3): NFL resting bids go back to EXACTLY Pinnacle fair. Research: rest at fair with fill
# evidence +31.8% n32, CLV +0.68% - the only 12K variant with positive CLV; the 1c-under bid fills mostly on losers.
K12_V2_NFL_BID_CENTS = int(os.environ.get("EXEC_12K_V2_NFL_BID_CENTS") or "0")
# ------------------------------------------------------------------ 12K v3 (Peter, Dec 14 2:43 PM: "Do it")
# NFL only, on top of every v2 rule: the first qualifying print must ALSO have at least one exchange whose this-side money is
# in ITS OWN top third, ranked against the earlier NFL 12K first prints in the feed (past only - causal). Fewer than
# K12_V3_MIN_PAST earlier prints to rank against = no play (fails closed).
# Basis (Dec 14, 84 NFL 12K prints Oct 23 - Dec 6, causal ranks): any exchange top third, spread taken 20-7 +45.7%
# [95% +13..+78], halves +65.5/+27.2; rest at fair 11-2 +69.3%; no exchange top third 30-25 +7.9%. The cut was chosen after
# seeing the per-exchange split - expect less live. Stop rule (Peter, Dec 14): after 20 v3 plays, stop if ROI < -10%
# (reviewed by Claude and reported), plus the existing $1,000 loss stop.
K12_V3 = (os.environ.get("EXEC_12K_V3") or "on").strip().lower() != "off"
K12_V3_TOP = 2.0 / 3.0
K12_V3_MIN_PAST = 8
K12_V2_LOSS_STOP = 1000.0
K12_V2_PNL_MAX_AGE_H = 3.0
K12_V2_TIERS = ((3, {"kalshi": 4881000.0, "novig": 227000.0, "prophetx": 89000.0}, 300.0),
                (2, {"kalshi": 3299000.0, "novig": 124000.0, "prophetx": 46000.0}, 200.0),
                (1, {"kalshi": 25000.0, "novig": 25000.0, "prophetx": 25000.0}, 100.0))
if K12_V2:
    K12_DAILY_RISK, K12_MAX_PLAYS, K12_MIN_MONEY = 1000.0, 6, 25000.0   # Peter's v2 caps; the old env values are void
else:
    K12_DAILY_RISK = float(os.environ.get("EXEC_12K_DAILY_RISK", "") or "1200")   # Peter, 28 Nov
    K12_MAX_PLAYS = int(os.environ.get("EXEC_12K_MAX_PLAYS", "") or "5")          # Peter left it at 5 (28 Nov)
    K12_MIN_MONEY = float(os.environ.get("EXEC_12K_MIN_MONEY", "") or "12000")    # per-book depth floor
# 12h <= lead < 24h, in minutes. The HIGH end is EXCLUSIVE, per the registered spec. Peter's relay
# said my earlier 719/720/1440/1441 boundary tests "match this" - they did not: the old code and
# test admitted exactly 1440 (24h on the nose). Written to the spec, and the test now pins 1439 in
# and 1440 OUT. One minute, one play, so it is worth the correction rather than the assumption.
K12_LEAD_LO, K12_LEAD_HI = 240.0, 2880.0   # Dec 6 (Peter): 4h <= lead < 48h (was 720/1440); high end still EXCLUSIVE


def k12_v3_ranks(x, prior):
    """(ok, why, ranks): 12K v3's size test. ranks = {book: share of EARLIER NFL 12K first prints with this-side money at or
    below this print's, on that book}. ok when any book is in its own top third. Pure; fails closed."""
    ranks = {}
    for b in K12_TRIGGER_BOOKS:
        past = [k12_book_depth(p, b) for p in prior]
        past = [v for v in past if v and v > 0]
        here = k12_book_depth(x, b)
        if len(past) < K12_V3_MIN_PAST or not here:
            continue
        ranks[b] = round(sum(v <= here for v in past) / len(past), 3)
    if not ranks:
        return False, f"v3: fewer than {K12_V3_MIN_PAST} earlier 12K prints to rank the money against", ranks
    if any(r >= K12_V3_TOP - 1e-9 for r in ranks.values()):
        return True, "ok", ranks
    return False, "v3: no exchange's money in its own top third", ranks


def k12_v3_label(ranks):
    """'Kalshi top 21%' style text for the books in their own top third (Telegram/reason wording, Dec 14)."""
    nm = {"kalshi": "Kalshi", "novig": "Novig", "prophetx": "ProphetX"}
    r = {b: v for b, v in (ranks or {}).items() if v is not None and v >= K12_V3_TOP - 1e-9}
    return ", ".join(f"{nm.get(b, b)} top {max(1, round(100 * (1 - v)))}%" for b, v in sorted(r.items(), key=lambda kv: -kv[1])) or "-"


def k12_band(lead_min):
    """The band a first print's lead falls in, for band-by-band grading (Dec 6 ruling)."""
    h = (lead_min or 0) / 60.0
    return "under 4h" if h < 4 else "4-12h" if h < 12 else "12-24h" if h < 24 else "24-48h" if h < 48 else "48h+"
K12_LEAGUE = "NFL"
K12 = {"risk": 0.0, "keys": set(), "known": False}
# Dec 12 (Peter, 6:01 AM: "Add nhl not paper only"): 12K v2 NHL on the same engine. Trigger = ANY NHL moneyline money
# alert (the $25k bars found 1 NHL game in the backtest); bet = the money's side of Pinnacle's main puck line, resting at
# fair only, $100 to win. Its OWN caps (6 games, $1,000 risk a day) and its OWN $1,000 loss stop, tracked separately
# from NFL: K12N is NHL's exposure, filled from the same ledger by the key's league. Rides the same K12_PAUSED switch.
K12_NHL = (os.environ.get("EXEC_12K_NHL") or "on").strip().lower() == "on"
# Dec 17, 2:00 PM (Peter: "Approved: pause automated 12K NHL v2 immediately. Keep the strategy running in shadow/paper
# mode under the exact existing production rules ... No new live orders or replacement bids ... No restart without my
# approval"). NHL triggers are still detected and decided exactly as before; every NHL decision is refused for money
# and recorded as PAPER ONLY. ON by default so a missing variable can never re-arm it; only "off" re-arms it, and that
# needs Peter's approval. NFL 12K v3 is untouched.
K12_NHL_PAPER = (os.environ.get("EXEC_12K_NHL_PAPER") or "on").strip().lower() != "off"
# Dec 18, 2:20 PM (Peter: "Pause automated Lane 1 NBA Unders immediately. Continue paper tracking. Preserve tonight's
# Orlando position. Leave football and all other strategies unchanged. Resume only with your approval."): Lane 1's NBA
# totals UNDERS place nothing - no take, no resting or replacement bid - while EXEC_L1_NBA_UNDERS_PAPER is on (default on;
# only "off" re-arms them). The alerts are still graded on paper. Existing orders and fills are untouched; nothing is
# cancelled. Every other Lane 1 market and every other lane is unchanged.
L1_NBA_UNDERS_PAPER = (os.environ.get("EXEC_L1_NBA_UNDERS_PAPER") or "on").strip().lower() != "off"
L1_NBA_UNDERS_PAPER_WHY = "LANE 1 NBA UNDERS PAUSED - PAPER ONLY (Peter, Dec 18 2:20 PM; resume only with his approval)"


def l1_nba_under(p):
    """True for an NBA totals UNDER play (by its derived key; the bet text when no key can be derived)."""
    p = p or {}
    if str(p.get("sport") or p.get("league") or "").strip().upper() != "NBA":
        return False
    parts = (derive_key(p) or "").split("|")
    if len(parts) >= 4:
        return parts[2] == "total" and parts[3].strip().upper() == "UNDER"
    return str(p.get("bet") or "").strip().lower().startswith("under")


def l1_nba_unders_paper(r):
    """Hard guard used at every order entry: a Lane 1 NBA under while that market is paused."""
    return bool(L1_NBA_UNDERS_PAPER and lane_of(r or {}) == "rules" and l1_nba_under((r or {}).get("play")))
K12_NHL_PAPER_WHY = "12K v2 NHL PAUSED - PAPER ONLY (Peter, Dec 17 2:00 PM; no restart without his approval)"


def K12_NHL_TAG():
    """Dec 17: every 12K NHL notification says PAPER ONLY while the pause is on."""
    return "[12K v2 NHL - PAPER ONLY, NO ORDER] " if K12_NHL_PAPER else "[12K v2 NHL] "


def k12_nhl_paper(r):
    """True when this decision is a 12K NHL play while NHL is paper-only. Hard guard used at every order entry."""
    lv, p = (r or {}).get("live") or {}, (r or {}).get("play") or {}
    return bool(K12_NHL_PAPER and (lv.get("lane") == "12k" or p.get("source") == "12k") and k12_league(p) == "NHL")
K12N = {"risk": 0.0, "keys": set(), "known": False}
# Dec 12, 12:33 PM (Peter: "Make it 15", after "we should allow more than 10 because most won't be executed"): NHL's
# play cap is 15 games a day. NFL stays at 6. NHL's $1,000 daily risk limit and $1,000 loss stop are unchanged.
K12_NHL_MAX_PLAYS = 15
# Dec 12, 12:42 PM (Peter: "2000 is ok"): NHL's daily RISK limit is $2,000 (resting bids still count at full stake), so
# the 15-game cap can actually be reached. NFL stays $1,000. NHL's $1,000 cumulative LOSS stop is unchanged.
K12_NHL_DAILY_RISK = 2000.0

K12_NHL_PAPER_FILE = "health/k12_nhl_paper.json"


def k12_nhl_paper_record(r, lk, v2x):
    """Dec 17 (Peter): 12K v2 NHL in paper mode under the exact production rules. Called only for a decision that
    passed every live gate (first print, band, fresh Pinnacle quote, manual hold, conflicts, the NHL caps and the loss
    stop as read from live exposure) and would have rested a bid. Records ONE paper bid per play key in the private
    registry - the price the bid would have rested at (Pinnacle fair after fee), line, times - and sends NO
    notification (Peter, Dec 17 2:43 PM) - logged only. Paper caps (15 plays, $2,000 risk a day ET) are applied to paper plays plus
    today's live NHL exposure, as production would have. Never raises; a failed write sends nothing (retried next run)."""
    try:
        p, e = r.get("play") or {}, r.get("entry") or {}
        key = lane_strip(lk) if lk else str(p.get("play_key"))
        cur, why_r = registry.read_json(K12_NHL_PAPER_FILE)
        if cur is None and why_r != "http 404":
            return False
        items = (cur or {}).get("items") if isinstance((cur or {}).get("items"), dict) else {}
        if key in items:
            return True                                   # first decision only: never re-recorded or re-notified
        now = datetime.now(timezone.utc)
        et_day = (now - timedelta(hours=5)).strftime("%Y-%m-%d")
        today = [v for v in items.values() if v.get("et_day") == et_day]
        risk = float(v2x.get("rest_risk") or 0)
        n = len(today) + len(K12N["keys"])
        at_risk = sum(float(v.get("paper_risk") or 0) for v in today) + float(K12N["risk"] or 0)
        cap_why = ("paper play cap 15 reached" if n + 1 > K12_NHL_MAX_PLAYS else
                   "paper daily risk limit $2,000 reached" if at_risk + risk > K12_NHL_DAILY_RISK + 1e-9 else "")
        line = e.get("line") if e.get("line") is not None else p.get("line")
        af = e.get("price_after_fee")
        items[key] = {"decided_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "et_day": et_day, "league": "NHL",
                      "game": p.get("game"), "bet": p.get("bet"), "line": line,
                      "bid_am_after_fee": af, "fair_utc": p.get("k12_fair_utc"), "start_utc": p.get("start_utc"),
                      "alerted_utc": p.get("alert_utc"), "unit_to_win": v2x.get("unit"),
                      "k12_band": p.get("k12_band"),
                      "paper_risk": risk if not cap_why else 0.0, "status": "capped: " + cap_why if cap_why else "resting (paper)",
                      "expires_utc": (iso_t(p.get("start_utc")) - timedelta(minutes=REST_BEFORE_MIN)).strftime("%Y-%m-%dT%H:%M:%SZ")
                      if iso_t(p.get("start_utc")) else None}
        if not registry.put_json(K12_NHL_PAPER_FILE, {"items": items, "updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")},
                                 "12K NHL paper bid"):
            return False
        # Dec 17, 2:43 PM (Peter): no notifications for paused / paper-only strategies - logged internally only.
        # A paused strategy that ATTEMPTS a real order still alerts (live_order/rest_bid refusals go through refuse()).
        print(f"12K NHL paper bid recorded ({'capped' if cap_why else 'resting'}) - paper only, no notification", flush=True)
        return True
    except Exception as ex_:
        print(f"12K NHL paper record failed ({type(ex_).__name__}) - retried next run", flush=True)
        return False



def k12_league(x):
    """'NFL' / 'NHL' for a row, play or ledger key; '' otherwise."""
    if isinstance(x, str):
        lg = lane_strip(x).split("|")[0] if x else ""
    else:
        lg = (x or {}).get("league") or (x or {}).get("sport") or ""
    return str(lg).strip().upper()


def k12_state(league):
    """The exposure dict a 12K league is capped on: NHL has its own, everything else is NFL's."""
    return K12N if str(league or "").strip().upper() == "NHL" else K12


K12_TRIGGER_BOOKS = ("kalshi", "novig", "prophetx")


def k12_book_depth(x, book):
    """THIS-SIDE depth at ONE book on ONE entry, as dollars. A book absent from depth_by_book is
    $0.00 and therefore fails the condition - never None, never skipped.

    Peter's registered definition, relayed 28 Nov: the condition reads depth_by_book's per-book
    `this_side` on a SINGLE moneyline entry. It is NOT the row's own `new_money`, and it is NOT a
    cross-row join. My first build read `new_this_side` and so measured only the primary book's new
    print - 210 NFL rows each with one book - and concluded the conjunction was unsatisfiable. It
    was the wrong field: the conjunction lives in `this_side`.

    Book names vary in case between feeds, so the lookup is case-insensitive."""
    d = (x or {}).get("depth_by_book") or {}
    want = str(book or "").strip().lower()
    for k, v in d.items():
        if str(k).strip().lower() == want and isinstance(v, dict):
            try:
                return float(v.get("this_side") or 0.0)
            except (TypeError, ValueError):
                return 0.0
    return 0.0


def k12_trigger_ok(x):
    """The base 12K trigger, as registered Nov 25-26 and relayed by Peter on 28 Nov: ONE main-feed
    moneyline entry whose depth_by_book `this_side` is >= $12,000 on EACH of Kalshi, Novig AND
    ProphetX. That three-book conjunction is what "12K" names.

    Read from a single entry - no cross-row join. A book missing from depth_by_book is $0 and fails.

    The worked example Peter supplied, which is the acceptance case: Detroit Lions, first qualifying
    print 2026-11-25T21:15:54Z, Kalshi $3,774,670 / Novig $61,428 / ProphetX $39,131 - all three
    over $12k, so it qualifies. Kalshi's figure is FULL-BOOK depth; that is the rule as registered
    and backtested, and his instruction was explicit: do not re-derive it."""
    if not isinstance(x, dict) or x.get("market") != "moneyline":
        return False
    return all(k12_book_depth(x, b) >= K12_MIN_MONEY for b in K12_TRIGGER_BOOKS)


def k12_qualifies(x):
    """Row conditions for an 12K TRIGGER: NFL, and the 12K all-three-books moneyline print. Pure -
    no timing and no first-print rule, which k12_select applies, the same split as
    dogs_qualifies/dogs_select.

    The league field is `league`, NOT `sport`: every row in this feed has sport None, so reading
    sport returns an empty cohort. Checked against the feed rather than assumed - a selection that
    silently matches nothing is the failure that looks like "no plays today"."""
    if not isinstance(x, dict):
        return False
    lg = str(x.get("league") or "").strip().upper()
    if K12_V2 and K12_NHL and lg == "NHL":   # Dec 12: any NHL moneyline money alert (as backtested, U2)
        return x.get("market") == "moneyline" and x.get("price_american") is not None
    return (lg == K12_LEAGUE
            and x.get("price_american") is not None
            and k12_trigger_ok(x))


def k12_tier(x):
    """(tier, to_win) for a 12K v2 trigger row: the HIGHEST tier whose bar this print clears on EVERY book, or (None, None).
    Flat fallback (EXEC_12K_V2_FLAT=on): the tier is still recorded, the size is $100.
    NHL (Dec 12) has no size bar: tier 0, $100 to win."""
    if str((x or {}).get("league") or "").strip().upper() == "NHL":
        return 0, 100.0
    for tier, bars, unit in K12_V2_TIERS:
        if all(k12_book_depth(x, b) >= bars[b] for b in K12_TRIGGER_BOOKS):
            return tier, (100.0 if K12_V2_FLAT else unit)
    return None, None


def prob_to_american(p):
    """Fraction -> American. The inverse of american_to_prob, so the two cannot drift."""
    p = float(p)
    if not (0.0 < p < 1.0):
        return None
    return int(round(-100.0 * p / (1.0 - p))) if p >= 0.5 else int(round(100.0 * (1.0 - p) / p))


def k12_same_game(a, b):
    """True when two feed entries are the same matchup, across book dialects.

    "Chicago vs Detroit" and "Chicago Bears vs Detroit Lions" are one play. The matching is
    liquidity_monitor.same_game - the monitor's OWN team-token matcher, not a second one written
    here. One normaliser, so the lane's dedupe cannot drift from the monitor's."""
    try:
        return lm.same_game(a, b) is not None
    except Exception:
        return False


def k12_side_tokens(x):
    """Team tokens for a side name, or an empty set."""
    try:
        return lm.toks(str(x or ""), None) or set()
    except Exception:
        return set()


def k12_same_side(want, cand, others=()):
    """True when `cand` names the same team as `want`, across dialects - and UNAMBIGUOUSLY so.

    A plain token intersection is NOT safe here and would bet the wrong team. Measured:
    toks("New York Giants") = {new, york, giants} and toks("New York Jets") = {new, york, jets}, so
    they intersect on the city and a bare `ta & tb` returns True. In a Giants-vs-Jets game that
    matches the JETS spread row to a GIANTS trigger - a live bet on the opposite outcome. Same for
    the two Los Angeles and the two New York clubs, and for the feed's truncated dialects
    ("Los Angeles C" vs "Los Angeles R").

    So a match must also be BETTER than every rival name in `others`: strictly more overlapping
    tokens than any other team in the same game. Ties lose, which keeps it fail-closed - an
    ambiguous side yields no play rather than a guessed one. With `others` empty this is the old
    behaviour and is only safe where the caller has already fixed the team set, so every caller in
    this lane passes the game's other team."""
    w, c = k12_side_tokens(want), k12_side_tokens(cand)
    if not w or not c:
        return False
    hit = len(w & c)
    if not hit:
        return False
    for o in others or ():
        if len(w & k12_side_tokens(o)) >= hit:
            return False
    return True


def k12_spread_play(rows, trig):
    """The spread play for a trigger: the earliest DIRECT spread entry for that game and side, and
    only if there is no direct entry at all, the earliest MIRRORED one.

    Peter's spec, 28 Nov: "the spread for that game and side from the same feed - the earliest
    spread entry; if the only spread entry is the mirrored 'NOT <team> wins by over <L>' form, the
    play is <team> -<L> at the complement price (1 minus that entry's best fraction, converted to
    American)."

    TWO TIERS, not one ordering, and the distinction is material. "if the ONLY spread entry is the
    mirrored form" makes direct entries preferred outright, so a direct row is taken even when a
    mirrored row for the same game came in earlier - which happened in 24 of 46 plays on the
    2026-10-25 replay, sometimes at a different line and price. An independent review read the old
    first line of this docstring ("the EARLIEST spread entry") as a single time ordering across
    both forms and correctly called the two readings undecided; Peter settled it on 28 Nov -
    direct-first, earliest within each tier - and that is what the code below does. Both halves are
    pinned behaviourally in test_12k_lane.py, because a mutation to either `[0]` survived the whole
    suite until then, and this row sets the bet line AND evaluate()'s bet-only-at floor.

    So the MIRRORED case is not "bet the other team's row as listed" - which is what my first build
    did, and it would have bet the wrong side at the wrong price. It is the SAME team at -L, priced
    at the complement. Returns (play_row, note) or (None, reason)."""
    same = [x for x in rows if x.get("market") == "spread" and k12_same_game(x, trig)]
    if not same:
        return None, "no spread entry for this game"
    direct = [x for x in same if k12_same_side(trig.get("side"), x.get("side"),
                                               others=_k12_rivals(x, trig))]
    if direct:
        return dict(direct[0]), "direct"
    mir = [x for x in same if "not " in str(x.get("side_label") or "").lower()
           and k12_same_side(trig.get("side"), _k12_mirror_team(x),
                             others=_k12_rivals(x, trig))]
    if not mir:
        return None, "spread entry exists but names neither our side nor its mirror"
    m = mir[0]
    try:
        frac = float(m.get("best_price"))
    except (TypeError, ValueError):
        return None, "mirrored spread entry has no readable price"
    am = prob_to_american(1.0 - frac)
    if am is None:
        return None, f"mirrored complement price out of range ({frac!r})"
    line = m.get("line")
    try:
        line = -abs(float(line))      # <team> -L: the favourite side of the mirrored statement
    except (TypeError, ValueError):
        return None, "mirrored spread entry has no readable line"
    return dict(m, side=trig.get("side"), line=line, best_price=round(1.0 - frac, 4),
                best_price_american=am, price_american=am,
                k12_mirrored_from=m.get("side_label")), "mirrored"


def _k12_rivals(row, trig):
    """Every team named in this game OTHER than the one the trigger is on - the names a side match
    has to beat. Drawn from both rows, because the two feeds spell teams differently and a rival
    missing from the list is a rival the uniqueness test cannot rule out.

    The same-club exclusion is BIDIRECTIONAL, and that is the whole point of this function. It used
    to drop only names equal to or a SUPERSET of the trigger side, so a SUBSET survived: against a
    long trigger ("Seattle Seahawks") the candidate row's own short dialect ("Seattle") stayed in
    the rival list and defeated the candidate with itself - one overlapping token each, a tie, and
    k12_same_side fails closed. 27 of the 32 NFL clubs have a short dialect in this feed, so the
    long-trigger -> short-row direction failed for nearly all of them. Measured on liquidity/
    alerts.json replayed at 2026-10-25: 44 plays became 46, with `Chicago @ Detroit` moving from
    Detroit +1.5 (-111) to Detroit +2.5 (-108) - a FULL POINT, and since evaluate()'s bet-only-at
    floor is built from that line, a mis-anchored line also weakens the floor. Two matchups (KC vs
    Seattle, LV vs SF) were not played at all.

    A subset or superset of `want` is the same club in another dialect and must go. Anything else
    stays: in a same-city game neither "Los Angeles Rams" nor "Los Angeles Chargers" is a subset of
    the other, so both survive and the uniqueness test still refuses an ambiguous side."""
    want = k12_side_tokens((trig or {}).get("side"))
    out = []
    for t in list((row or {}).get("teams") or []) + list((trig or {}).get("teams") or []):
        tt = k12_side_tokens(t)
        if not tt or not want:
            continue
        if tt == want or tt >= want or tt <= want:   # same club, either dialect direction
            continue
        out.append(t)
    return out


def _k12_mirror_team(x):
    """The team named inside a mirrored label: "NOT Detroit wins by over 1.5" -> "Detroit"."""
    t = str(x.get("side_label") or "")
    low = t.lower()
    if "not " not in low:
        return ""
    after = t[low.index("not ") + 4:]
    for cut in (" wins by over", " wins by", " covers"):
        k = after.lower().find(cut)
        if k != -1:
            return after[:k].strip()
    return after.strip()


K12_SKIPS = collections.Counter()   # filled by k12_select: reason -> rows passed over this run
K12_MISS = "TRIGGERED in band but no playable spread"
K12_MISSES = []   # Dec 9: the trigger rows behind K12_MISS, for the lane watch's MANUAL PLAY alert (bookkeeping only)
# Dec 9 (Peter, 3:00-3:02 PM: "BOT IS FASTER ... I DONT HAVE TIME", "Pinnacle fair or better", "Skip games I already
# hold", "BID IF NOT THERE"): a trigger inside the band with NO spread print is no longer left to Peter. It is priced at
# PINNACLE'S NO-VIG FAIR for that team at Pinnacle's main spread, from the odds screen the main feed refreshes every few
# minutes. The take gate is that fair price after fees with ZERO tolerance (take_tol_cents); nothing at fair -> the
# lane's existing resting bid at that same number (Novig / Kalshi, T-30 expiry, every guard unchanged). Held same side
# -> the existing "duplicate" skip; held other side -> the existing CONFLICT skip. Unit, caps, band: unchanged.
K12_FAIR_SRC = "Pinnacle fair (no spread print)"
K12_FAIR_N = [0]
K12_V3_HIST = [None]   # Dec 17: NFL first prints available to v3's ranking this run (None = k12_select not run)
K12_FAIR_MAX_AGE_MIN = 20.0
# Dec 12 (Peter, pre-launch: "require a fresh Pinnacle quote before placing each bid"): a 12K v2 resting bid is placed
# only if the Pinnacle quote its price came from is at most this old AT THE MOMENT OF PLACING (the screen refreshes about
# every 5 minutes, so 10 allows one missed refresh). Older -> no bid this run; the next run re-prices it.
K12_FAIR_MAX_AGE_AT_BID_MIN = float(os.environ.get("EXEC_12K_FAIR_AT_BID_MIN") or "10")
ODDS_SCREEN = os.environ.get("EXEC_ODDS_SCREEN", "") or "odds_screen.json"


def k12_load_odds():
    try:
        with open(ODDS_SCREEN) as fh:
            return json.load(fh)
    except Exception:
        return None


def k12_fair_spread(x, odds, now):
    """(spread row priced at Pinnacle's no-vig fair, None) or (None, why). Never guessed: a stale screen, a game or side
    that does not match exactly one team, or no Pinnacle spread on that game -> no row (the trigger stays a MISS)."""
    if not isinstance(odds, dict):
        return None, "odds screen unreadable"
    up = iso_t(odds.get("updated_utc"))
    if not up or (now - up).total_seconds() / 60.0 > K12_FAIR_MAX_AGE_MIN:
        return None, "odds screen stale"
    st, side = iso_t(x.get("start_utc")), x.get("side")
    teams = [t for t in (x.get("teams") or []) if t]
    if not st or len(teams) != 2 or not side:
        return None, "trigger teams or start unreadable"
    lg = str(x.get("league") or "NFL").strip().upper()   # Dec 12: NHL rides the same path (Pinnacle main puck line)
    tk = lambda v: lm.toks(str(v or ""), lg)
    g = None
    for c in odds.get("games") or []:
        cs = iso_t(c.get("start"))
        if c.get("lg") != lg or not cs or abs((cs - st).total_seconds()) > 6 * 3600:
            continue
        names = [c.get("away"), c.get("home")]
        if all(any(tk(t) & tk(n) for n in names) for t in teams):
            g = c
            break
    if g is None:
        return None, "game not on the odds screen"
    nm = [n for n in (g.get("away"), g.get("home")) if tk(n) & tk(side)]
    if len(nm) != 1:
        return None, "side does not match exactly one team"
    nm = nm[0]
    pin = (((g.get("books") or {}).get("pinnacle") or {}).get("s") or {})
    fair = (((g.get("fair") or {}).get("s") or {}).get(nm))
    if nm not in pin or not fair:
        return None, "no Pinnacle spread to take fair from"
    try:
        ln, fp = float(fair[0]), int(fair[1])
    except (TypeError, ValueError, IndexError):
        return None, "fair unreadable"
    if abs(fp) < 100:
        return None, "fair unreadable"
    return dict(x, market="spread", line=ln, price_american=fp, book="pinnacle", k12_fair=True,
                k12_fair_utc=odds.get("updated_utc")), None


def k12_select(rows, now, odds=None):
    """(plays, skipped) for the 12K lane.

    ONE play per matchup, from the FIRST qualifying print only, and first-side-only: a later
    qualifying print on the opposite side is skipped, not played. Matching is across book dialects,
    so "Chicago vs Detroit" and "Chicago Bears vs Detroit Lions" are the same play.

    The lead test (4-48h since Dec 6; 12-24h before) is applied to THAT first print's own lead, not to now: a play whose first
    qualifying print was 30h out does not become eligible by being re-read at 20h. The high end is
    EXCLUSIVE (lead < 24h), per the registered spec."""
    elig = [x for x in (rows or []) if isinstance(x, dict) and not x.get("artifact")
            and not x.get("close_suspect") and iso_t(x.get("alerted_utc"))
            and str(x.get("book") or "").strip().lower() not in DOGS_NOT_BETTABLE]
    elig.sort(key=lambda x: iso_t(x.get("alerted_utc")))
    out, taken, skipped = [], [], 0
    K12_SKIPS.clear()   # Dec 8: WHY rows were passed over, so the log can separate a real miss from routine repeats
    K12_MISSES.clear()
    K12_FAIR_N[0] = 0
    # Dec 17: v3 ranks a print against EARLIER NFL first prints. `taken` holds only games not yet started, so in production
    # the history was the current week's unstarted games - "fewer than 8 earlier prints" on every trigger, and v3 failed
    # closed on all of them (0 bets since Dec 14). `seen` keeps every matchup's first qualifying print, started or not.
    seen = []
    for x in elig:
        if not k12_qualifies(x):
            continue
        if not any(k12_same_game(x, s) for s in seen):
            seen.append(x)
        if any(k12_same_game(x, t) for t in taken):
            skipped += 1          # the matchup already fired on its first print; first side stays
            K12_SKIPS["repeat print of a matchup that already fired"] += 1
            continue
        at, st = iso_t(x.get("alerted_utc")), iso_t(x.get("start_utc"))
        if not st or not at or st <= now:
            skipped += 1
            K12_SKIPS["game started or time unreadable"] += 1
            continue
        lead = (st - at).total_seconds() / 60.0
        if not (K12_LEAD_LO <= lead < K12_LEAD_HI):
            taken.append(x)       # it WAS this matchup's first qualifying print - just not 12K
            skipped += 1
            K12_SKIPS["first print outside the 4-48h band"] += 1
            continue
        if K12_V2:
            # v2: Pinnacle's main spread at this moment, always - the spread-print path is the retired strategy
            prior = [t for t in seen if t is not x and str(t.get("league") or "").strip().upper() == "NFL"
                     and iso_t(t.get("alerted_utc")) < iso_t(x.get("alerted_utc"))]
            taken.append(x)
            ranks3 = None
            if K12_V3 and str(x.get("league") or "").strip().upper() == "NFL":
                ok3, why3, ranks3 = k12_v3_ranks(x, prior)
                if not ok3:
                    skipped += 1
                    K12_SKIPS[why3[:60]] += 1
                    continue
            tier, unit = k12_tier(x)
            fr, fwhy = k12_fair_spread(x, odds, now) if odds is not None else (None, "no odds screen passed")
            if tier is None or fr is None:
                skipped += 1
                K12_SKIPS[K12_MISS] += 1
                K12_MISSES.append(dict(x, k12_fair_why=fwhy if fr is None else "below tier 1",
                                       **({"k12_v3": True, "k12_v3_ranks": ranks3} if ranks3 is not None else {})))
                continue
            out.append(dict(fr, k12_lead_min=round(lead, 1), k12_trigger_utc=x.get("alerted_utc"),
                            k12_spread_source="Pinnacle main spread (12K v2)", k12_v2=True, k12_tier=tier,
                            k12_unit=unit, k12_trigger_depth={b: k12_book_depth(x, b) for b in K12_TRIGGER_BOOKS},
                            **({"k12_v3": True, "k12_v3_ranks": ranks3} if ranks3 is not None else {})))
            K12_FAIR_N[0] += 1
            continue
        spr, note = k12_spread_play(elig, x)
        taken.append(x)
        if spr is None:
            # Dec 9: no spread print -> Pinnacle's fair at its main spread (odds=None keeps the old pure behavior)
            fr, fwhy = k12_fair_spread(x, odds, now) if odds is not None else (None, "no odds screen passed")
            if fr is not None:
                out.append(dict(fr, k12_lead_min=round(lead, 1), k12_trigger_utc=x.get("alerted_utc"),
                                k12_spread_source=K12_FAIR_SRC,
                                k12_trigger_depth={b: k12_book_depth(x, b) for b in K12_TRIGGER_BOOKS}))
                K12_FAIR_N[0] += 1
                continue
            skipped += 1          # triggered, but no playable spread - never bet the ML instead
            K12_SKIPS[K12_MISS] += 1
            K12_MISSES.append(dict(x, k12_fair_why=fwhy))
            continue
        out.append(dict(spr, k12_lead_min=round(lead, 1), k12_trigger_utc=x.get("alerted_utc"),
                        k12_spread_source=note,
                        k12_trigger_depth={b: k12_book_depth(x, b) for b in K12_TRIGGER_BOOKS}))
    K12_V3_HIST[0] = sum(1 for t in seen if str(t.get("league") or "").strip().upper() == "NFL")
    return out, skipped


def k12_bet(x):
    """The bet string for a selected 12K spread play, or None when it cannot be read safely.

    Same format and the same never-guess rule as dogs_bet: `line` is the BETTOR'S signed handicap,
    so a spread is f"{side} {line:+g} ({am:+d})". It differs in ONE way, deliberately: the side is
    validated against the row's teams with the TOKEN matcher, not string equality. A 12K play's side
    comes from the moneyline trigger ("Detroit Lions") while the spread row it is priced from may
    name it in another dialect ("Detroit"), and dogs_bet's `str(sd) in dogs_teams(x)` would reject
    that - silently dropping every mirrored and cross-dialect play. Still never guessed: a side that
    matches NEITHER team returns None and the play is skipped and counted."""
    sd, ln, am = x.get("side"), x.get("line"), x.get("price_american")
    if not sd or am is None or ln is None:
        return None
    # The side must match EXACTLY ONE of the row's teams. Passing the rivals matters here too: with
    # a bare intersection, "New York Giants" matches both New York clubs and the check proves
    # nothing about which team is being bet.
    _ts = list(x.get("teams") or [])
    if sum(1 for t in _ts if k12_same_side(sd, t, others=[o for o in _ts if o != t])) != 1:
        return None
    try:
        return f"{sd} {float(ln):+g} ({int(am):+d})"
    except (TypeError, ValueError):
        return None


def k12_plays(now):
    """The 12K lane's candidates, as PLAY DICTS for the shared downstream path.

    THIS FUNCTION WAS MISSING, and an independent review caught it. k12_select existed, was tested
    66 ways and was called by nothing but tests: no producer, so the lane selected nothing in
    production and flipping EXEC_12K_LIVE would have placed nothing at all. The end-to-end "46
    plays" replay called k12_select directly, which proved the function and not the lane - exactly
    CLAUDE.md's no-op that looks like success, and it got as far as a merge gate.

    LIQ-MAIN only, like DOGS: the cohort was measured on this feed.

    k12_entry is what the downstream price gate reads. It carries the SELECTED row's own price and
    line - which for a mirrored play are the complement price and the -L line that k12_spread_play
    computed, not the raw mirror's - so the order is priced at the alert number for the side being
    bet. Without it r["entry"] is {} and rest_bid refuses with "alert after-fee price unknown"."""
    try:
        with open(DOGS_FEED) as fh:
            a = json.load(fh)
        rows = a if isinstance(a, list) else (a.get("alerts") or [])
    except Exception as ex:
        LOG.append(f"liquidity feed unreadable (12k): {type(ex).__name__}")
        return []
    sel, skipped = k12_select(rows, now, k12_load_odds())
    if K12_FAIR_N[0]:
        LOG.append(f"12K: {K12_FAIR_N[0]} trigger(s) with no spread print priced at Pinnacle fair (zero tolerance, bid at fair if not there)")
    out, seen = [], set()
    for x in sel:
        bet = k12_bet(x)
        if not bet:
            skipped += 1
            continue
        p = {"sport": x.get("league") or "", "game": x.get("game") or "", "bet": bet,
             "start_utc": x.get("start_utc"), "late": False, "source": "12k",
             "alert_utc": x.get("k12_trigger_utc") or x.get("alerted_utc"),
             "rules": {"verdict": "AGREE", "gate": None,
                       "reason": "12K (NFL, $12k+ this-side depth on Kalshi+Novig+ProphetX on the "
                                 "ML print, first print 4-48h out, spread played)"},
             "k12_entry": {"alert_utc": x.get("k12_trigger_utc") or x.get("alerted_utc"),
                           "book_key": x.get("book"),
                           "price_after_fee": x.get("price_american"),
                           "alert_price_raw": x.get("price_american"),
                           "point": x.get("line"), "line": x.get("line"),
                           "sport": x.get("league"), "bet": None,
                           "k12_spread_source": x.get("k12_spread_source")},
             # Dec 6: the band travels with the play and into the ledger row, so each band is graded on its own
             "k12_lead_min": x.get("k12_lead_min"), "k12_band": k12_band(x.get("k12_lead_min")),
             # Dec 9: priced at Pinnacle fair because no spread print existed - zero take tolerance (take_tol_cents)
             "k12_fair": bool(x.get("k12_fair")),
             # Dec 11: 12K v2 - tier and the WHOLE position's to-win (take half + rest half)
             "k12_v2": bool(x.get("k12_v2")), "k12_tier": x.get("k12_tier"), "k12_unit": x.get("k12_unit"),
             "k12_fair_utc": x.get("k12_fair_utc")}   # Dec 12: when the Pinnacle quote was read - checked again at the bid
        if x.get("k12_v3"):   # Dec 14: v3 on the Telegram tag and reason
            p.update(k12_v3=True, k12_v3_ranks=x.get("k12_v3_ranks"))
        if x.get("k12_v2"):
            _trig = ("NHL, any moneyline money alert" if str(x.get("league")).upper() == "NHL"
                     else f"NFL tier {x.get('k12_tier')}, money on every book at or above the tier bar"
                     + (f"; v3 top-third money: {k12_v3_label(x.get('k12_v3_ranks'))}" if x.get("k12_v3") else ""))
            p["rules"] = dict(p["rules"], reason=(f"12K {'v3' if x.get('k12_v3') else 'v2'} ({_trig}, first print 4-48h out): Pinnacle main spread, to win "
                                                  f"${float(x.get('k12_unit') or 0):,.0f} - "
                                                  + ("all of it resting at fair (rest-only)"
                                                     if (str(x.get("league")).upper() == "NHL" or K12_V2_NFL_MODE == "rest_only") else
                                                     "taken at Pinnacle fair or better after fees, the unfilled balance resting at fair"
                                                     if K12_V2_NFL_MODE == "take_then_rest" else
                                                     f"half taken at the best exchange price (<= {K12_V2_TAKE_TOL_CENTS}c "
                                                     f"under fair), half resting at fair")))
        if x.get("k12_fair") and not x.get("k12_v2"):
            p["rules"] = dict(p["rules"], reason=p["rules"]["reason"] + "; no spread print, so priced at Pinnacle's "
                                                   "no-vig fair - fair or better only, bid at fair if not there")
        k = derive_key(p)
        if not k:
            skipped += 1
            continue
        if k in seen:
            continue
        seen.add(k)
        out.append(dict(p, play_key="12k|" + k))
    if skipped:
        # Dec 8: one line used to lump ~240 routine repeats and started games with the one case that is a real miss.
        # A trigger in band with no playable spread, or a bet string that cannot be read, is now named on its own line.
        unread = skipped - sum(K12_SKIPS.values())
        if K12_SKIPS.get(K12_MISS) or unread > 0:
            LOG.append(f"12K MISS: {K12_SKIPS.get(K12_MISS, 0)} trigger(s) in the 4-48h band with no playable spread, "
                       f"{max(unread, 0)} with an unreadable bet - never guessed")
        LOG.append("12K passed over (routine): " + ", ".join(f"{v} {k}" for k, v in sorted(K12_SKIPS.items())
                                                            if k != K12_MISS) )
        # Dec 17 (Peter: a permanent alert for insufficient or disappearing ranking history). lane_health reads this line:
        # history below v3's minimum, or a drop from the previous run, fails the 12K lane loudly.
        _short = sum(v for k, v in K12_SKIPS.items() if k.startswith("v3: fewer than"))
        LOG.append(f"12K v3 history: {K12_V3_HIST[0]} NFL first prints; {_short} trigger(s) refused for short history")
    return out


K12V2_PNL = {}


def k12v2_loss_ok(now=None, league="NFL"):
    """(ok, why): 12K v2's $1,000 cumulative-loss pause (Peter, Dec 11). Read once per run from the private registry's
    health/k12v2_pnl.json (written by k12v2_pnl.py from every graded v2 order). Unreadable, missing or older than
    K12_V2_PNL_MAX_AGE_H refuses - the pause can never be skipped by a broken grader."""
    now = now or datetime.now(timezone.utc)
    if "doc" not in K12V2_PNL:
        try:
            _d, _why = registry.read_json("health/k12v2_pnl.json")
            K12V2_PNL["doc"] = _d if isinstance(_d, dict) else {"_error": _why or "missing"}
        except Exception as ex:
            K12V2_PNL["doc"] = {"_error": type(ex).__name__}
    d = K12V2_PNL["doc"] or {}
    lg = str(league or "NFL").strip().upper()
    if d.get("_error") or not isinstance(d.get("pnl"), (int, float)):
        return False, "12K v2 loss ledger unreadable - refusing (the $1,000 pause cannot be checked)"
    # Dec 12: each league has its own $1,000 stop. pnl_by_league is written by k12v2_pnl.py; a league missing from it
    # refuses (NHL until the grader's first run), except NFL on a pre-split file, where the total WAS NFL.
    byl = d.get("pnl_by_league")
    if isinstance(byl, dict):
        if not isinstance(byl.get(lg), (int, float)):
            return False, f"12K v2 {lg} loss ledger has no {lg} line - refusing (the $1,000 pause cannot be checked)"
        pnl_lg = float(byl[lg])
    elif lg == "NFL":
        pnl_lg = float(d["pnl"])
    else:
        return False, f"12K v2 loss ledger not split by league yet - {lg} refuses (the $1,000 pause cannot be checked)"
    t = iso_t(d.get("updated_utc"))
    if not t or (now - t).total_seconds() > K12_V2_PNL_MAX_AGE_H * 3600:
        return False, "12K v2 loss ledger stale - refusing (the $1,000 pause cannot be checked)"
    if pnl_lg <= -K12_V2_LOSS_STOP + 1e-9:
        return False, (f"12K v2 {lg} PAUSED: cumulative result {pnl_lg:+,.2f} has reached the "
                       f"${K12_V2_LOSS_STOP:,.0f} loss stop (Peter, Dec 11; per league since Dec 12)")
    return True, "ok"


def k12_gate(risk, key=None, league="NFL"):
    """(ok, why) for ONE 12K order of `risk` dollars. Fail closed, and identical in shape to
    ncs_gate, r1_gate and board_gate: unknown exposure, the play cap, an unreadable or zero risk, or
    the daily risk limit all refuse.

    In-run accumulation comes from lane_consume(), which charges a placed play's combined exposure
    straight into K12["risk"]/["keys"] after dispatch - so reading those dicts here already counts
    what this run has committed, and two plays in one pass are never both measured on the run-start
    figure. Written against lane_consume deliberately: an earlier draft of this gate called a
    lane_counts() helper that exists only on a DISCARDED branch of mine, which would have raised
    AttributeError on the first live 12K order. This lane's own test caught it."""
    # Nov 28 (Peter): "add the mandatory shared-ledger precondition". Same rule DOGS has carried
    # since 23 Nov, and for the same reason: the home Novig runner only CLAIMS a play's one unit
    # from the shared ledger when EXEC_UNIT_LEDGER is on, and 12K routes to Novig - so a live 12K
    # order requires the ledger ENFORCED, one budget and one play identity across the cloud and the
    # runner. An independent review found 12K had no such check while DOGS did, so with the ledger
    # off 12K would have placed with nothing reserved on either leg. Production runs it on today,
    # so this changes no behaviour now; it removes the configuration in which it could.
    if _unit_ledger_mode() != "on":
        return False, (f"12K needs the shared unit ledger enforced (EXEC_UNIT_LEDGER is "
                       f"'{_unit_ledger_mode()}', not 'on') - fail closed")
    S, lg = k12_state(league), str(league or "NFL").strip().upper()   # Dec 12: NHL capped on its own K12N
    key = lane_strip(key) if key else key   # Dec 12: the cap set holds stripped keys only
    if not S["known"]:
        return False, "12K exposure unknown this run (ledger unreadable) - fail closed"
    if K12_V2:
        ok, why = k12v2_loss_ok(league=lg)
        if not ok:
            return False, why
    _cap = K12_NHL_MAX_PLAYS if lg == "NHL" else K12_MAX_PLAYS   # Dec 12: NHL 15, NFL 6
    n = len(S["keys"]) + (0 if (key and key in S["keys"]) else 1)
    if n > _cap:
        return False, (f"12K {lg} play cap: {len(S['keys'])} already submitted or resting today "
                       f"(ET), cap {_cap}")
    try:
        risk = float(risk or 0)
    except Exception:
        return False, "12K order risk unreadable - fail closed"
    if risk <= 0:
        return False, "12K order risk is zero - fail closed"
    _lim = K12_NHL_DAILY_RISK if lg == "NHL" else K12_DAILY_RISK   # Dec 12: NHL $2,000, NFL $1,000
    if S["risk"] + risk > _lim + 1e-9:
        return False, (f"12K {lg} daily risk limit: ${S['risk']:,.2f} already at risk today (ET) + "
                       f"${risk:,.2f} would exceed ${_lim:,.0f}")
    return True, (f"ok (12K {lg} today: {len(S['keys'])}/{_cap} plays, "
                  f"${S['risk']:,.2f}/${_lim:,.0f} at risk)")


# ---------------------------------------------------------------- BM1 (Board + Move, bot lane)
# Peter, Dec 6 2026 (11:33 ET): "If novig at fair or better the bot should play." His answers to the build questions:
#   books   the best of the bot's books (LIVE_BOOKS) at Pinnacle's no-vig fair or better after fees, ONE bet; whatever
#           does not fill rests as a NOVIG bid at fair or better ("I want Novig to bid on the rest at fair or better
#           if not filled").
#   overlap when the bot bets it, no alert to Peter.
#   size    "$100 to win", 10 a day - the 10 is SHARED with BM1's manual alerts (the watcher counts both).
# The trigger is board_move.py's (Bets Board money + Pinnacle 1.5-pt move in 30 min + Hard Rock 1.5 behind,
# pre-game, one per game-direction, Peter's manual holds and tracker checked). The watcher records the flag; this lane
# prices it. The ALERT NUMBER is Pinnacle's no-vig fair at the flag, so the shared price gate takes nothing worse.
# ON by workflow default (Peter, Dec 6 11:50 "leave it all on"; again Dec 7 7:25 AM "I didn't want this off. I want
# it in" - Hard Rock-only is his manual play, a bot book at fair or better is the bot's). Briefly off Dec 7 ~7:00 AM
# from a misread ruling. The repo variable EXEC_BM1_LIVE=off turns it off. Off, the lane logs WOULD PLACE only.
BM1_LIVE = (os.environ.get("EXEC_BM1_LIVE") or "off").strip().lower() == "on"   # money switch (repo variable; Peter flips it)
BM1_UNIT = 300.0          # Dec 14 (Peter: "Adjust them"; was 200, Dec 13; 100 before): BM1 totals, to win 300 at minus, risk 300 at plus
BM1_NHL_ML_UNIT = 100.0   # Dec 14 (Peter): BM1 NHL moneylines, to win 100 (3-5 so far)
BM1_DAILY_RISK = float(os.environ.get("EXEC_BM1_DAILY_RISK", "") or "2500")   # Dec 13 (Peter): 2500 a day; was 1300 at unit 100
BM1_MAX_PLAYS = int(os.environ.get("EXEC_BM1_MAX_PLAYS", "") or "10")         # Peter: 10 a day
BM1_FRESH_MIN = 15.0      # a flag's fair price is minutes old at best; older flags are not priced
BM1_FEED = os.environ.get("BM_PLAYS", "") or "board_move_plays.jsonl"
BM1_LIVE_STATUS = ("to_bot",)                          # switch on: the watcher handed these to the bot
# Dec 10 (Peter, 11:39 AM ET: "NHL totals: OFF for live execution and manual play pushes"). The watcher marks these
# "paused_paper" and never hands them over; this is the executor's own refusal as well (defense in depth), so a stale or
# hand-edited "to_bot" row in a paused market still places nothing and sends nothing. Mirrors board_move.PAUSED.
BM1_PAUSED = {("NHL", "total")}
BM1_DRY_STATUS = ("to_bot", "pushed", "below_fair")    # switch off: price every guard-passed flag, place nothing
BM1 = {"risk": 0.0, "keys": set(), "known": False}
# Dec 6 (Peter, 8:49 PM + the 9:20 PM answers): BM1 bids FOLLOW FAIR. "Yes 2. But needs to adjust to fair" - late triggers
# may bid, every BM1 Novig bid is short and is re-posted at Pinnacle's CURRENT fair, "10 min" bids, "5 min before start".
# Novig bids cannot be moved (the home runner has no cancel), so a bid lives 10 minutes and the next one goes up only once
# the runner's own read proves the last one ENDED with a read fill. Nothing here relaxes a guard: every round passes the
# same claims, shared unit ledger, lane cap, daily stop and venue re-read as the first bid.
BM1_REST_TTL_MIN = 10.0       # each BM1 bid lives 10 minutes (Peter)
BM1_REST_STOP_MIN = 5.0       # no BM1 bid rests past 5 minutes before the start (Peter)
BM1_REST_MIN_LIFE_S = 300     # book_live.novig_place refuses a GTT under 5 minutes; asked for here, not discovered there
BM1_MIN_LEAD_MIN = BM1_REST_STOP_MIN + BM1_REST_MIN_LIFE_S / 60.0   # 10: a trigger later than this cannot rest 5 minutes


def bm1_bet(x):
    """The bet at the price in fair_price, e.g. 'Under 40 (-111)' or 'New York Rangers ML (+105)'. None if unreadable.
    Dec 7: bm1_plays passes the ALERT price in that field (the take threshold); the key never carries a price."""
    try:
        fp = int(x["fair_price"])
        if x.get("market") == "total":
            if x.get("side") not in ("OVER", "UNDER") or x.get("line") is None:
                return None
            return f"{'Over' if x['side'] == 'OVER' else 'Under'} {float(x['line']):g} ({fp:+d})"
        if x.get("market") == "moneyline" and x.get("side") and " @ " in str(x.get("game") or ""):
            if x["side"] not in str(x["game"]).split(" @ ", 1):
                return None
            return f"{x['side']} ML ({fp:+d})"
    except (KeyError, TypeError, ValueError):
        return None
    return None


def bm1_select(rows, now, live=None):
    """(rows to price, skipped). Fresh (flagged within BM1_FRESH_MIN), pre-game, guard-passed, with a fair price."""
    live = BM1_LIVE if live is None else live
    ok_status = BM1_LIVE_STATUS if live else BM1_DRY_STATUS
    out, skipped = [], 0
    for x in rows or []:
        if not isinstance(x, dict) or x.get("status") not in ok_status:
            continue
        if (x.get("league"), x.get("market")) in BM1_PAUSED:
            continue   # Dec 10 (Peter): paper only - never priced, placed, bid or pushed
        t, st = iso_t(x.get("utc")), iso_t(x.get("start_utc"))
        if t and st and (st <= now or (now - t).total_seconds() / 60.0 > BM1_FRESH_MIN):
            # Dec 8: an EXPIRED flag (game started, or older than BM1_FRESH_MIN - it had its runs when it was fresh) is
            # not "not priced". Counting it made every run report the Dec 6 Green Bay and Houston flags as unpriced.
            continue
        if not t or not st or t > now + timedelta(minutes=2):
            skipped += 1
            continue
        if x.get("fair_price") is None:
            skipped += 1
            continue
        out.append(x)
    return out, skipped


def _am_dec(am):
    a = float(am)
    return 1 + (a / 100 if a > 0 else 100 / -a)


def _dec_am(d):
    d = float(d)
    return int(round((d - 1) * 100)) if d >= 2 else int(round(-100 / (d - 1)))


def bm1_pricing(x, fair_now=None):
    """Dec 7 (Peter, 8:23 AM - BM1 pricing priority): the two prices every BM1 decision and alert uses.
      ALERT = Hard Rock's own price at the trigger (it carries no fee): the FLOOR - never accept worse, even if
              Pinnacle's fair moves against us.
      FAIR  = Pinnacle's no-vig price at the exact line NOW (bm1_fair_now); the flag's own fair when Pinnacle cannot be
              read now, labelled as such.
    The take threshold is ALERT; a fill at or above FAIR is the FAIR_OR_BETTER tier, one between the two ALERT_OR_BETTER."""
    fp, fd = (fair_now or bm1_fair_now)(x)
    t = iso_t(x.get("utc"))
    if fp is not None:
        fair_am, fair_dec = int(fp), float(fd)
        src = f"Pinnacle no-vig, {datetime.now(timezone.utc).astimezone(lm.ET):%-I:%M %p} ET"
    else:
        fair_am, fair_dec = int(x["fair_price"]), float(x.get("fair_dec") or _am_dec(x["fair_price"]))
        src = (f"Pinnacle no-vig at the flag, {t.astimezone(lm.ET):%-I:%M %p} ET - not readable now" if t
               else "Pinnacle no-vig at the flag - not readable now")
    alert_am = int(x["hr_price"]) if x.get("hr_price") is not None else fair_am
    return {"alert": alert_am, "alert_dec": round(_am_dec(alert_am), 4), "fair": fair_am, "fair_dec": round(fair_dec, 4),
            "fair_src": src, "flag_et": (f"{t.astimezone(lm.ET):%-I:%M %p} ET" if t else "")}


def bm1_bid_am(p):
    """Dec 7 (Peter: "Fair, never below alert"): a BM1 Novig bid sits at the BETTER of current fair and the alert price
    - fair is the priority, and if fair has moved worse than the alert price the bid holds at the alert price."""
    ds = [float(d) for d in (p.get("bm1_fair_dec"), p.get("bm1_alert_dec")) if d]
    return _dec_am(max(ds)) if ds else None


def bm1_floor_cost(r):
    """Novig order cost at BM1's floor - the Hard Rock alert price - or None.

    Dec 10 (Peter: "GO", item 3 - fills). The plan prices a take at the best level on screen; the order reaches Novig
    40-70 s later and is fill-or-kill, so one level moving away loses the whole play (Vikings @ Patriots Over 39.5,
    REJECTED at -104 with ~$10.9k available down to the -110 alert). BM1's price rule is "alert price or better"
    (Dec 7, Rule A), and Novig fills the best resting prices first (15 of 78 past bot fills came in better than their
    limit), so a BM1 Novig take is sent with its limit AT the alert price: it fills at the best prices still there and
    fails only if the depth runs out before the floor. Novig takes no pre-game fee, so cost = 1 / decimal, rounded DOWN
    to Novig's 0.001 tick so the limit is never worse than the alert. The contract count is unchanged (sized at the best
    price); the reservation covers the worst case and the unit ledger still caps it."""
    p = r.get("play") or {}
    try:
        d = float(p.get("bm1_alert_dec"))
    except (TypeError, ValueError):
        return None
    if not d > 1.0:
        return None
    return math.floor(1000.0 / d) / 1000.0


MONITOR_STALE_MIN = 15   # Dec 10: no lane-health check for this long = every active lane is UNVERIFIED


def monitor_heartbeat_due(age_min, now):
    """Pure: alert on a silent lane-health monitor at most once per 30 minutes, without state - the executor runs
    every ~5 minutes, so the 5-minute slot after 15, 45, 75 ... minutes is one message per half hour."""
    if age_min is None:
        return now.minute % 30 < 5
    return age_min >= MONITOR_STALE_MIN and (age_min - MONITOR_STALE_MIN) % 30 < 5


def monitor_heartbeat_check(now=None):
    """The executor (the one job cron-job.org runs every 5 minutes) watches the watcher: the lane-health heartbeat in the
    private registry must be under MONITOR_STALE_MIN old. Read-only apart from the alert; never gates anything."""
    import registry
    now = now or datetime.now(timezone.utc)
    d, why = registry.read_json("health/lane_health.json")
    if d is None and str(why).startswith("http 404"):
        return None                   # not deployed yet: the monitor writes it on its first check
    t = iso_t((d or {}).get("checked_utc")) if isinstance(d, dict) else None
    age = (now - t).total_seconds() / 60 if t else None
    if age is not None and age < MONITOR_STALE_MIN:
        return age
    if monitor_heartbeat_due(age, now):
        tg_push("LANE HEALTH MONITOR DOWN",
                "LANE HEALTH MONITOR DOWN: "
                + (f"no lane check for {age:.0f} min" if age is not None else f"heartbeat unreadable ({why})")
                + ".\nEvery active lane is UNVERIFIED until it resumes - zero plays cannot be trusted. Sent by the executor.")
    return age


GTT_TAKE_LANES = ("rules", "board", "12k")   # Dec 10 (Peter: "Yes fix") - BM1 has its own rule (bm1_take_ttl_ms)


def novig_take_ttl_ms(r, limit_cost, now=None):
    """GTT life (ms) for a TAKE on Novig, or None = fill-or-kill as before.

    Dec 10 (Peter: "Yes fix"). Novig takes go to the home PC and their result comes back a run later, so rest_wanted()
    can never see an empty fill-or-kill there - the Oct 28 rule ("nothing filled at the number -> rest a bid until 30 min
    before the start") never ran for Novig: Oct 28 - Dec 10, 55 Novig takes filled and 5 came back REJECTED, each lost
    whole. Lane 1, Board V4 and 12K takes on Novig now go GTT: fill what is there at the take price or better and rest
    the remainder at that same price until REST_BEFORE_MIN before the start - rest_bid's own cutoff and its 10-minute
    minimum life (under it, fill-or-kill). Only when the take price is at the alert's after-fee number or better, so the
    resting part never sits at the 2c tolerance (rest_bid rests "at the alert's after-fee number (no 2c extra)"); a take
    using the tolerance stays fill-or-kill. BM1: bm1_take_ttl_ms. DOGS, R1 and every other lane: unchanged."""
    lane = lane_of(r)
    p = r.get("play") or {}
    if lane == "bm1":
        return bm1_take_ttl_ms(p, limit_cost, now)
    if lane not in GTT_TAKE_LANES:
        return None
    st = iso_t(p.get("start_utc"))
    try:
        c = float(limit_cost)
        a = int((r.get("entry") or {}).get("price_after_fee"))
    except Exception:
        return None
    if not st or not (0 < c < 1) or 1.0 / c < _am_dec(a) - 1e-9:
        return None
    now = now or datetime.now(timezone.utc)
    exp = min(now + timedelta(hours=24), st - timedelta(minutes=REST_BEFORE_MIN))
    secs = (exp - now).total_seconds()
    return int(secs * 1000) if secs >= 600 else None


def bm1_take_ttl_ms(p, limit_cost, now=None):
    """GTT life (ms) for a BM1 TAKE on Novig, or None = fill-or-kill as before.

    Dec 10 (Peter, after Vikings @ Patriots Over 39.5 came back REJECTED: the fill-or-kill at -104 found less than the
    full size 40 seconds after the read, so nothing filled and nothing rested - "Fix it" / "You can fill partial and rest
    the bid"): a BM1 take on Novig goes GTT. It fills whatever is there at the take price or better now and RESTS the
    remainder at that same price until BM1_REST_STOP_MIN before the start (Peter, Dec 10 3:53 AM: "Why only 10 minutes.
    Should stay" - not a 10-minute bid window; capped at the runner's 24 h GTT limit). bm1_reposts treats it as the bid
    on file: if Novig ends it early and unfilled, the next round re-posts at Pinnacle's current fair (existing BM1 bid
    rules, unchanged: any fill ends the rounds).
    Only when the take price is at fair or better, so the resting part never sits below fair (bids: "Fair, never below
    alert"); a take between the alert floor and fair stays fill-or-kill. A re-post round is a bid already (rest_bid),
    never this path. A window under BM1_REST_MIN_LIFE_S (Novig refuses a GTT under 5 minutes) stays fill-or-kill."""
    if p.get("source") != "bm1" or p.get("bm1_round"):
        return None
    st = iso_t(p.get("start_utc"))
    fd = p.get("bm1_fair_dec")
    try:
        c = float(limit_cost)
    except Exception:
        return None
    if not st or not fd or not (0 < c < 1) or 1.0 / c < float(fd) - 1e-9:
        return None
    now = now or datetime.now(timezone.utc)
    exp = min(now + timedelta(hours=24), st - timedelta(minutes=BM1_REST_STOP_MIN))
    secs = (exp - now).total_seconds()
    return int(secs * 1000) if secs >= BM1_REST_MIN_LIFE_S else None


def bm1_tier(fill_dec, p):
    """FAIR_OR_BETTER when the price is at or above the fair the decision used, else ALERT_OR_BETTER (Peter, Dec 7:
    track the two separately). Below the alert price cannot happen - it is the floor."""
    try:   # against fair AS SHOWN (whole American cents) - the number the alert prints and the bid rounds to
        return "FAIR_OR_BETTER" if float(fill_dec) >= _am_dec(int(p.get("bm1_fair"))) - 1e-9 else "ALERT_OR_BETTER"
    except (TypeError, ValueError):
        return None


def bm1_best(r):
    """(after-fee american, venue name) of the best price any bot venue shows at the play's EXACT line, or None."""
    best = None
    for b in BOOKS:
        x = (r.get("books") or {}).get(b) or {}
        if x.get("status") != "ok" or not x.get("exact_line") or x.get("best_price_american") is None:
            continue
        d = _am_dec(x["best_price_american"])
        if best is None or d > best[0]:
            best = (d, int(x["best_price_american"]), BOOK_NAME.get(b, b))
    return None if best is None else best[1:]


BM1_HEAD = {   # Dec 7 (Peter, MANDATORY TELEGRAM CLARITY): one of these four leads every BM1 alert
    "manual": "\U0001F7E2 MANUAL PLAY \u2014 ACTION REQUIRED",
    "filled": "\U0001F916 BOT FILLED \u2014 DO NOT BET",
    "working": "\U0001F7E1 BOT ORDER WORKING \u2014 DO NOT BET",
    "none": "\U0001F534 NO PLAY \u2014 DO NOT BET",
}


def bm1_block(p, r, status):
    """The four lines every BM1 alert leads with (Peter, Dec 7): ALERT PRICE, FAIR PRICE, BEST AVAILABLE, STATUS."""
    nm = str(p.get("bet") or "").split(" (")[0]
    b = bm1_best(r or {})
    return [(f"ALERT PRICE: {nm} {int(p['bm1_hr_price']):+d} (Hard Rock, {p.get('bm1_flag_et') or 'at the trigger'})"
             if p.get("bm1_hr_price") is not None else "ALERT PRICE: unknown"),
            (f"FAIR PRICE: {int(p['bm1_fair']):+d} ({p.get('bm1_fair_src') or 'Pinnacle no-vig'})"
             if p.get("bm1_fair") is not None else "FAIR PRICE: unknown"),
            (f"BEST AVAILABLE: {b[0]:+d} {b[1]} (after fees)" if b
             else "BEST AVAILABLE: none - no bot venue shows this exact line"),
            f"STATUS: {status}"]


def bm1_plays(now):
    """BM1's candidates, as PLAY DICTS for the shared downstream path (the same shape as k12_plays)."""
    try:
        rows = [json.loads(l) for l in open(BM1_FEED) if l.strip()]
    except FileNotFoundError:
        return []
    except Exception as ex:
        LOG.append(f"BM1 feed unreadable: {type(ex).__name__}")
        return []
    sel, skipped = bm1_select(rows, now)
    out, seen = [], set()
    for x in sel:
        try:
            pr = bm1_pricing(x)
        except Exception as ex:
            LOG.append(f"BM1: a flag's prices are unreadable ({type(ex).__name__}) - not priced")
            skipped += 1
            continue
        bet = bm1_bet(dict(x, fair_price=pr["alert"]))   # Dec 7: the bet at the ALERT price - the take threshold
        if not bet:
            skipped += 1
            continue
        p = {"sport": x.get("league") or "", "game": x.get("game") or "", "bet": bet,
             "start_utc": x.get("start_utc"), "late": False, "source": "bm1", "alert_utc": x.get("utc"),
             "rules": {"verdict": "AGREE", "gate": None,
                       "reason": "BM1 (Bets Board money + Pinnacle 1.5-pt move in 30 min + Hard Rock 1.5 behind; "
                                 "best venue after fees - Pinnacle fair or better first, never worse than the Hard "
                                 "Rock alert price)"},
             # Dec 7 (Peter, 8:23 AM): the take threshold is the ALERT price (the floor) and the best venue wins; a fill
             # at or above FAIR is tracked apart from one between the two. Novig bids: bm1_bid_am.
             "bm1_hr_price": pr["alert"], "bm1_alert_dec": pr["alert_dec"], "bm1_fair": pr["fair"],
             "bm1_fair_dec": pr["fair_dec"], "bm1_fair_src": pr["fair_src"], "bm1_flag_et": pr["flag_et"],
             "bm1_hr_playable": pr["alert_dec"] >= pr["fair_dec"] - 1e-9,
             "bm1_entry": {"alert_utc": x.get("utc"), "book_key": "pinnacle",
                           "price_after_fee": pr["alert"], "alert_price_raw": pr["alert"],
                           "point": x.get("line"), "line": x.get("line"), "sport": x.get("league"), "bet": None}}
        k = derive_key(p)
        if not k:
            skipped += 1
            continue
        if k in seen:
            continue
        seen.add(k)
        out.append(dict(p, play_key="bm1|" + k))
    if skipped:
        LOG.append(f"BM1: {skipped} FRESH flag(s) not priced (time, fair price or bet unreadable - never guessed)")
    return out


def bm1_gate(risk, key=None):
    """(ok, why) for ONE BM1 order of `risk` dollars. Same shape and the same fail-closed rules as k12_gate,
    including the shared-ledger precondition: BM1 rests on Novig, which claims from that ledger."""
    if _unit_ledger_mode() != "on":
        return False, (f"BM1 needs the shared unit ledger enforced (EXEC_UNIT_LEDGER is "
                       f"'{_unit_ledger_mode()}', not 'on') - fail closed")
    if not BM1["known"]:
        return False, "BM1 exposure unknown this run (ledger unreadable) - fail closed"
    key = lane_strip(key) if key else key   # Dec 12: the cap set holds stripped keys only
    n = len(BM1["keys"]) + (0 if (key and key in BM1["keys"]) else 1)
    if n > BM1_MAX_PLAYS:
        return False, (f"BM1 play cap: {len(BM1['keys'])} already submitted or resting today "
                       f"(ET), cap {BM1_MAX_PLAYS}")
    try:
        risk = float(risk or 0)
    except Exception:
        return False, "BM1 order risk unreadable - fail closed"
    if risk <= 0:
        return False, "BM1 order risk is zero - fail closed"
    if BM1["risk"] + risk > BM1_DAILY_RISK + 1e-9:
        return False, (f"BM1 daily risk limit: ${BM1['risk']:,.2f} already at risk today (ET) + "
                       f"${risk:,.2f} would exceed ${BM1_DAILY_RISK:,.0f}")
    return True, (f"ok (BM1 today: {len(BM1['keys'])}/{BM1_MAX_PLAYS} plays, "
                  f"${BM1['risk']:,.2f}/${BM1_DAILY_RISK:,.0f} at risk)")


def bm1_tok(kind, p):
    return "xbm1" + kind + hashlib.sha1((derive_key(p) or p.get("play_key") or "").encode()).hexdigest()[:12]


def bm1_once(kind, p):
    """True the first time this BM1 play gets this kind of alert (store claim, as refusal_first). A store failure
    sends: told twice beats told nothing."""
    try:
        tok = bm1_tok(kind, p)
        if registry.enabled() and registry.claim_token(tok):
            registry.mark_handled([tok], "reported")
            return True
        return not registry.enabled()
    except Exception:
        return True


def bm1_manual_sent(p):
    """Was this play already handed to Peter as a MANUAL PLAY? Then the bot never bets it (no double exposure)."""
    try:
        return registry.enabled() and bm1_tok("m", p) in registry.token_set()
    except Exception:
        return False


def hr_snap_better(am):
    """Dec 13 (Peter: "hr line odds are only 5 ... make sure I can play it"): Hard Rock quotes American odds in steps of 5.
    The alert price and the minimum are snapped to that ladder on the bettor's side (-141 -> -140, +112 -> +115), so the
    floor given is a number he can actually bet and never worse than the computed price."""
    am = int(am)
    return -((-am) // 5) * 5 if am >= 0 else -((-am) // 5) * 5


BM1_DECISIONS = "health/bm1_decisions.json"


BM1_DEC_PENDING = {}   # Dec 16: BM1 decision lines whose write failed - retried at the end of the run, never inline


def _bm1_decision_write(new):
    """Merge {key: line} into the BM1 decision file. True only on a confirmed write."""
    cur, why_r = registry.read_json(BM1_DECISIONS)
    if cur is None and why_r != "http 404":
        return False                       # unreadable: never write over what we cannot see
    items = (cur or {}).get("items") if isinstance((cur or {}).get("items"), dict) else {}
    items.update(new)
    if len(items) > 300:
        for old in sorted(items, key=lambda x: items[x].get("utc", ""))[:len(items) - 300]:
            items.pop(old, None)
    return registry.put_json(BM1_DECISIONS, {"items": items, "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
                             "BM1 decision")


def bm1_decision(p, kind, why=""):
    """Dec 14 (Peter: every BM1 alert ends in a play or a recorded valid reason; Muse's ruling): one line per BM1 outcome that
    leaves NO order behind (manual / none / held), written at decision time to the private registry. Game, side, kind and the
    reason only - no stakes, no balances. Never raises and never delays or blocks an alert."""
    try:
        k = derive_key(p)
        if not k or not registry.enabled():
            return False
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        line = {"kind": kind, "why": str(why or "")[:140], "utc": now, "start_utc": p.get("start_utc") or ""}
        if _bm1_decision_write({k: line}):
            return True
        BM1_DEC_PENDING[k] = line          # Dec 16: retried at the end of the run (lane_decisions_record)
        return False
    except Exception:
        return False


LANE_DECISIONS = "health/lane_decisions.json"
DECISION_LANES = ("rules", "board", "12k", "r1", "dogs", "ncs")   # BM1 keeps its own file (bm1_decision); the manual Hard Rock lane is judged from its alert rows


def lane_decision_kind(r):
    """(kind, why) for one executor result: placed / rested / refused / skip / held / would_place (dry or not live)."""
    lv = r.get("live") or {}
    o, rs = lv.get("order") or {}, lv.get("rest") or {}
    if o.get("status") == "placed":
        return "placed", f"order {o.get('order_id') or ''}".strip()
    if rs.get("status") == "placed":
        return "rested", "resting bid placed"
    if o.get("status") and o.get("status") != "dry":
        return "refused", f"{o.get('status')}: {o.get('reason') or ''}"
    if rs.get("status") and rs.get("status") != "dry":
        return "refused", f"rest {rs.get('status')}: {rs.get('reason') or ''}"
    if r.get("verdict") == "HELD":
        return "held", str(r.get("reason") or "")
    if r.get("verdict") == "SKIP":
        return "skip", str(r.get("reason") or "")
    if lv and not lv.get("go"):
        return "not_live", "; ".join(str(w) for w in (lv.get("why") or []))
    return "would_place", "dry run / no live path"


def lane_decisions_record(results, now=None):
    """Dec 16 (Peter: "every qualifying trigger accounted for"): ONE registry write per run with the outcome of every
    Lane 1 / R1 / Board / 12K / Dogs / NCS play this run evaluated - the same no-silent-no-plays record BM1 has had since
    Dec 14. Keyed lane|alert_utc|game|bet; the newest outcome wins. Game, bet, outcome, reason only - no stakes, no
    balances. Never raises, never delays or blocks an order (it runs after the run's decisions)."""
    try:
        if not registry.enabled():
            return False
        new = {}
        ts = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for r in results or []:
            p = r.get("play") or {}
            lane = p.get("source") if p.get("source") in DECISION_LANES else ("rules" if p.get("source") in (None, "muse") else None)
            if not lane:
                continue
            kind, why = lane_decision_kind(r)
            k = f"{lane}|{p.get('alert_utc') or ''}|{p.get('game') or ''}|{p.get('bet') or ''}"
            new[k] = {"lane": lane, "kind": kind, "why": why[:140], "utc": ts, "alert_utc": p.get("alert_utc") or "",
                      "start_utc": p.get("start_utc") or "", "game": p.get("game") or "", "bet": p.get("bet") or ""}
        ok = True
        if new:
            ok = False
            # Dec 16 (Peter: failed decision writes retried automatically): re-read and merge each attempt, so a lost race
            # or a brief registry outage costs a few seconds after the orders, never the record. Runs after every order.
            for wait in DECISION_RETRY_S:
                if wait:
                    time.sleep(wait)
                cur, why_r = registry.read_json(LANE_DECISIONS)
                if cur is None and why_r != "http 404":
                    continue                   # unreadable: never write over what we cannot see - try again
                items = (cur or {}).get("items") if isinstance((cur or {}).get("items"), dict) else {}
                items.update(new)
                if len(items) > 1500:
                    for old in sorted(items, key=lambda x: items[x].get("utc", ""))[:len(items) - 1500]:
                        items.pop(old, None)
                if registry.put_json(LANE_DECISIONS, {"items": items, "updated_utc": ts}, "lane decisions"):
                    ok = True
                    break
        if BM1_DEC_PENDING:                    # BM1 lines that failed inline get the same retries here
            for wait in DECISION_RETRY_S:
                if wait:
                    time.sleep(wait)
                if _bm1_decision_write(dict(BM1_DEC_PENDING)):
                    BM1_DEC_PENDING.clear()
                    break
            ok = ok and not BM1_DEC_PENDING
        return ok
    except Exception:
        return False


DECISION_RETRY_S = (0, 2, 5, 10, 20)   # 5 attempts over ~37 s, all after the run's orders


def bm1_alert(p, kind, why="", r=None, status=None):
    """Peter, Dec 6 11:56: "alert me no matter what but make it clear when I need to manual play". Dec 7: every BM1
    alert leads with ALERT PRICE / FAIR PRICE / BEST AVAILABLE / STATUS (bm1_block)."""
    s_ = iso_t(p.get("start_utc"))
    when = f"Starts {s_.astimezone(lm.ET).strftime('%-I:%M %p')} ET." if s_ else ""
    hr = p.get("bm1_hr_price")
    if hr is not None:
        hr = hr_snap_better(hr)
        p = dict(p, bm1_hr_price=hr)
    nm = str(p.get("bet") or "").split(" (")[0]
    game = f"{p.get('sport') or ''} {p.get('game') or ''}".strip()
    bm1_decision(p, kind, why or str(status or ""))
    if kind in ("none", "held"):
        # Dec 13 (Peter "3": alert me with live plays no matter what, not ones I'm not supposed to play): a NO PLAY / bot-held
        # message asks nothing of him. Logged and counted (the caller's once-token is already spent), not pushed.
        print(f"BM1 {kind}: not pushed (nothing to act on)")
        return
    if kind == "manual":
        _risk, _tw = live_stake(int(hr), bm1_unit(p))
        title = f"{BM1_HEAD['manual']}: BM1 {nm} @ Hard Rock {int(hr):+d}"
        body = ["YOU NEED TO PLACE THIS. The bot is NOT betting it."] + bm1_block(
            p, r, status or ("MANUAL PLAY - no bot venue has the alert price or better, so only Hard Rock qualifies. "
                             "The bot has no order and no fill on this game.")) + [
            "BOOK: Hard Rock",
            f"BET: {nm} - this exact line only",
            f"MINIMUM PRICE: {int(hr):+d} (the alert price). A worse number or a worse price = NO BET.",
            f"SIZE: ${_risk:,.2f} to win ${_tw:,.2f}",
            "SENT: " + datetime.now(timezone.utc).astimezone(lm.ET).strftime("%-I:%M:%S %p") + " ET",   # Dec 13 (Peter: lines keep moving before he can enter): send time, to measure lateness
            game, when, "Tell Claude placed (price) or passed."]
    elif kind == "held":
        title = f"{BM1_HEAD['none']}: BM1 {nm} (bot held)"
        body = bm1_block(p, r, f"NO PLAY YET - the bot is held: {why}") + [
            f"REASON: {why}. Nothing is placed while held. The bot retries while the signal is under "
            f"{BM1_FRESH_MIN:.0f} min old and sends a new alert if that changes.", game, when]
    else:
        title = f"{BM1_HEAD['none']}: BM1 {nm}"
        body = bm1_block(p, r, "NO PLAY") + [f"REASON: {why or 'not stated'}", game, when]
    push(title, "\n".join(x for x in body if x))
    if kind == "manual":   # Dec 14 (Peter: "make ntfy only those manual alerts"): a copy in the manual-only Telegram chat
        push_manual(title, "\n".join(x for x in body if x))


def bm1_last_round(x, flags=None):
    """True when this BM1 Novig bid (a runner row) was the round that ran to the 5-minutes-before-start cutoff - the
    no-fill Peter is told about. Unknown start or unreadable times answer True: report rather than stay quiet."""
    try:
        if flags is None:
            flags = [json.loads(l) for l in open(BM1_FEED) if l.strip()]
        k = lane_strip(str(x.get("play_key") or ""))
        sts = [iso_t(f.get("start_utc")) for f in flags if isinstance(f, dict) and f.get("fair_price") is not None
               and bm1_bet(f) and derive_key({"sport": f.get("league") or "", "game": f.get("game") or "",
                                              "bet": bm1_bet(f)}) == k]
        st = max([t for t in sts if t], default=None)
        placed = datetime.strptime(str(x["placed_utc"])[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        exp = placed + timedelta(milliseconds=int(x.get("ttl_ms") or 0))
        if not st or not int(x.get("ttl_ms") or 0):
            return True
        # the last round can end anywhere from 20 minutes out (no later round fits) to the 5-minute cutoff: a bid ending
        # in that span is reported, so the end of the bidding is never silent (two reports at worst, never none)
        return exp >= st - timedelta(minutes=BM1_REST_TTL_MIN + BM1_MIN_LEAD_MIN)
    except Exception:
        return True


def bm1_fair_now(x):
    """(fair american, fair decimal) for a BM1 flag's exact line and side from Pinnacle NOW, or (None, why).

    Dec 6 (Peter: bids "need to adjust to fair"). The SAME read and arithmetic the BM1 watcher used to set the flag's own
    fair - board_move's event call, parse_event's no-vig split, side_p - so a re-post cannot price on a second opinion.
    One Odds API event call per re-post round; any failure answers None and that round waits for the next pass."""
    try:
        import board_move as bmv
        lg, eid = str(x.get("league") or ""), x.get("event_id")
        if lg not in bmv.SPORT or not eid or " @ " not in str(x.get("game") or ""):
            return None, "flag has no league, event or game"
        mk = "totals,alternate_totals" if x.get("market") == "total" else "h2h"
        d, _ = bmv.odds_get(f"/sports/{bmv.SPORT[lg]}/events/{eid}/odds",
                            {"bookmakers": "pinnacle", "markets": mk, "oddsFormat": "decimal"})
        k = bmv.rkey(x)
        e = (bmv.parse_event(d or {}).get("pinnacle") or {}).get(k)
        if not e or e.get("p") is None:
            return None, "Pinnacle has no two-sided price at this line now"
        fp = bmv.side_p(e["p"], k, x.get("side"), str(x["game"]).split(" @ ", 1)[1])
        if fp is None or not (0 < fp < 100):
            return None, "Pinnacle price unreadable"
        return bmv.am(100 / fp), round(100 / fp, 4)
    except Exception as ex:          # type only: the URL carries the key
        return None, f"Pinnacle read failed ({type(ex).__name__})"


def bm1_ledger_settle(leg, cls, ev, by):
    """Record an ENDED BM1 Novig bid in the shared unit ledger, so the next round's reservation can be judged.

    Without this the ledger keeps the ended bid's full ask held (nothing in production records a Novig outcome there),
    and every re-post would be refused as a second bet. Uses record_outcome's own release rule - terminal status, a READ
    fill and venue evidence - on the exact leg the home runner CLAIMED for this order (its row's ledger_leg), never a
    guess. True when the leg is terminal in the ledger after this call; False keeps the round from going up."""
    if _unit_ledger_mode() != "on":
        return True                      # nothing enforced to settle (and bm1_gate refuses in that mode anyway)
    v = (by or {}).get(str(nvr.normalize_ids(leg)["client_id"] or "")) or {}
    lid, pk = v.get("ledger_leg"), v.get("play_key")
    if not lid or not pk:
        LOG.append("BM1 re-post: the runner's row names no ledger leg for the last bid - not re-posted (fail closed)")
        return False
    try:
        import review_integration as _ri
        import review_store_registry as _rs
        import review_unit_reservation as _R
        store, key = _rs.RegistryStore(registry), _ri.key_from_registry(pk)
        got = store.read()
        cur = next((l for l in (((got or (None,))[0] or {}).get("legs") or [])
                    if l.get("key") == key and str(l.get("leg_id")) == str(lid)), None)
        if cur is None:
            LOG.append("BM1 re-post: the last bid's ledger leg is not in the ledger - not re-posted (fail closed)")
            return False
        if cur.get("terminal_verified") is True:
            return True                  # already settled (an earlier pass)
        f = float(ev.get("filled_usd") or 0.0)
        st = "filled" if cls == nvr.FILLED else "cancelled"
        note = (f"novig order {ev.get('venue_order_id') or ev.get('client_id')}: {ev.get('venue_status')}, filled "
                f"{f:.2f} of {float(ev.get('asked_usd') or 0):.2f} (home runner read, fill_read {ev.get('fill_read')})")
        for _a in range(5):
            try:
                _R.record_outcome(store, key, lid, st, f, True, note)
                return True
            except _R.ReservationRefused as ex:
                if "compare-and-swap" not in str(ex):
                    raise
                _R._cas_pause(_a)
    except Exception as ex:
        LOG.append(f"BM1 re-post: ledger settle failed ({type(ex).__name__}) - not re-posted, the bid keeps its hold")
    return False


def bm1_reposts(now, rows=None, flags=None, venue=None, fair=None):
    """Dec 6 (Peter): the next round of every live BM1 bid, re-priced at Pinnacle's CURRENT fair. Play dicts, or [].

    A round is built for a BM1 bet only when ALL of these hold - each failure waits for a later pass, none guesses:
      * BM1 and live are on and Novig is a resting book;
      * the bot already bid this bet on Novig (a MANUAL PLAY, a refusal or a take-only play never gets rounds);
      * no other lane has an order on this bet or any spelling of it (the first lane's bet is never stacked);
      * every BM1 Novig bid on file for it is PROVEN ENDED by the home runner's read - a terminal status AND a read fill
        (novig_reconcile.classify; OPEN or UNKNOWN waits) - and NOTHING has filled anywhere: a fill ends the rounds;
      * that ended bid is settled in the shared unit ledger on the leg the runner claimed for it;
      * the next bid can live 5 minutes and end 5 minutes before the start;
      * Pinnacle prices the flag's exact line now.
    The round then runs the ordinary BM1 path - evaluate's position and duplicate checks, claims, the shared ledger,
    the lane cap, the daily stop and the venue re-read - as a Novig bid only."""
    if not (BM1_LIVE and px_live.LIVE and "novig" in REST_BOOKS):
        return []
    held = {}
    try:
        rows = registry.rows() if rows is None else rows
    except Exception as ex:
        LOG.append(f"BM1 re-post: order rows unreadable ({type(ex).__name__}) - nothing re-posted")
        return []
    if rows is None:
        LOG.append("BM1 re-post: order rows unavailable - nothing re-posted")
        return []
    if venue is None:
        if VENUE["idx"][0] is None:
            VENUE["idx"], VENUE["why"] = nvr.load_venue()
        venue = VENUE["idx"]
    by, fb = venue
    if by is None:
        LOG.append(f"BM1 re-post: no Novig evidence ({VENUE.get('why')}) - nothing re-posted (fail closed)")
        return []
    if flags is None:
        try:
            flags = [json.loads(l) for l in open(BM1_FEED) if l.strip()]
        except Exception:
            flags = []
    fl = {}
    for x in flags or []:
        if not isinstance(x, dict) or x.get("fair_price") is None:
            continue
        if (x.get("league"), x.get("market")) in BM1_PAUSED:
            continue   # Dec 10 (Peter): no re-post rounds in a paused market - its bid is never renewed
        b = bm1_bet(x)
        k = derive_key({"sport": x.get("league") or "", "game": x.get("game") or "", "bet": b}) if b else None
        if k and (k not in fl or str(x.get("utc") or "") > str(fl[k].get("utc") or "")):
            fl[k] = x
    mine, other = {}, []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        k = lane_strip(str(row.get("key") or ""))
        if row.get("source") == "bm1":
            mine.setdefault(k, []).append(row)
        elif any((row.get(f) or {}).get("status") == "placed" for f in ("live_order", "live_rest")) \
                or any((x or {}).get("status") == "placed" for x in (row.get("live_more") or [])):
            other.append(k)
    out = []
    for k, rs in mine.items():
        _x0 = fl.get(k)
        _st0 = iso_t((_x0 or {}).get("start_utc"))
        if _st0:   # this game's orders only - the same two teams can meet again inside the registry's 4 days
            rs = [row for row in rs if iso_t(row.get("start_utc")) is None
                  or abs((iso_t(row.get("start_utc")) - _st0).total_seconds()) <= 3600]
        legs, takes = {}, []
        if any((row.get("live_rest") or {}).get("status") == "error" for row in rs):
            held[k] = "a bid's dispatch outcome is unknown - check Novig"
            continue
        # Dec 10 (Peter: "fill partial and rest the bid"): a BM1 take sent to Novig as GTT (bm1_take_ttl_ms) rests its
        # remainder, so it IS the bid on file. The journal row marks it resting (a fill-or-kill take never is); the run's
        # ledger row repeats the same order id in a trimmed shape, so the id - not the row - decides.
        gtt_ids = {str(t.get("order_id") or "") for row in rs
                   for t in [row.get("live_order") or {}]
                   if t.get("status") == "placed" and (t.get("bm1_take_gtt") is True or t.get("resting") is True)
                   and str(t.get("book") or "").lower() in ("novig", "novig.us")} - {""}
        for row in rs:
            lr = row.get("live_rest") or {}
            if lr.get("status") == "placed":
                legs[str(lr.get("order_id") or "")] = lr      # the journal row and the run's ledger row repeat one order
            for t in [row.get("live_order") or {}] + [x or {} for x in (row.get("live_more") or [])]:
                if t.get("status") == "placed":
                    if str(t.get("order_id") or "") in gtt_ids:
                        if t.get("resting") is True or str(t.get("order_id")) not in legs:
                            legs[str(t.get("order_id"))] = dict(t, book=t.get("book") or "novig")
                    else:
                        takes.append(t)
        if not legs:
            continue
        if "" in legs or any(str(l.get("book") or "").lower() not in ("novig", "novig.us") for l in legs.values()):
            held[k] = "a bid on file is not an identifiable Novig order"
            continue
        if any(o == k or same_bet(k, o) for o in other):
            held[k] = "another lane has an order on this bet"
            continue
        if any(_acct_fill(t) is None or float(_acct_fill(t) or 0) > 0 for t in takes):
            held[k] = "a take filled (or its fill is unknown) - no more rounds"
            continue
        x = fl.get(k)
        st_ = iso_t((x or {}).get("start_utc"))
        if not x or not st_:
            held[k] = "flag not on file"
            continue
        if now > st_ - timedelta(minutes=BM1_MIN_LEAD_MIN):
            continue                                   # the bidding window has closed: quietly done
        ended, filled = [], False
        for l in legs.values():
            cls, ev = nvr.classify(dict(l, resting=True), by, fb)
            vst = str(ev.get("venue_status") or "").upper()
            if cls in (nvr.UNKNOWN, nvr.OPEN) or vst in ("OPEN", "PENDING", "SENT", ""):
                ended = None
                break
            if float(ev.get("filled_usd") or 0) > 0:
                filled = True
            ended.append((l, cls, ev))
        if ended is None:
            held[k] = "the last bid is not proven ended yet"
            continue
        if filled:
            held[k] = "a bid filled - no more rounds"
            continue
        if not all(bm1_ledger_settle(l, c, e_, by) for l, c, e_ in ended):
            held[k] = "the ended bid could not be settled in the shared ledger"
            continue
        fp, fd = (fair or bm1_fair_now)(x)
        if fp is None:
            held[k] = f"no fair now ({fd})"
            continue
        pr = bm1_pricing(x, fair_now=lambda _x: (fp, fd))
        _bid = _dec_am(max(pr["fair_dec"], pr["alert_dec"]))   # Dec 7 (Peter: "Fair, never below alert")
        bet = bm1_bet(dict(x, fair_price=_bid))
        p = {"sport": x.get("league") or "", "game": x.get("game") or "", "bet": bet,
             "start_utc": x.get("start_utc"), "late": False, "source": "bm1", "alert_utc": x.get("utc"),
             "rules": {"verdict": "AGREE", "gate": None,
                       "reason": f"BM1 re-post round {len(legs)}: Pinnacle fair now {int(fp):+d} (flag fair "
                                 f"{int(x['fair_price']):+d}), alert {pr['alert']:+d}, bid {_bid:+d}"},
             "bm1_round": len(legs), "bm1_hr_price": pr["alert"], "bm1_alert_dec": pr["alert_dec"],
             "bm1_fair": pr["fair"], "bm1_fair_dec": pr["fair_dec"], "bm1_fair_src": pr["fair_src"],
             "bm1_flag_et": pr["flag_et"], "bm1_hr_playable": False,
             "bm1_entry": {"alert_utc": x.get("utc"), "book_key": "pinnacle",
                           "price_after_fee": _bid, "alert_price_raw": pr["alert"],
                           "point": x.get("line"), "line": x.get("line"), "sport": x.get("league"), "bet": None}}
        if not bet or derive_key(p) != k:
            held[k] = "re-priced bet does not match the bet on file"
            continue
        out.append(dict(p, play_key="bm1|" + k))
    if out or held:
        _why = {}
        for v in held.values():
            _why[v] = _why.get(v, 0) + 1
        LOG.append(f"BM1 re-post: {len(out)} round(s) to post (current fair, never below the alert); waiting/held: {_why or 'none'}")
    return out


def ncs_teams(x):
    """The two teams, taken from the GAME STRING, not from the row's own `teams` field.

    `teams` is not trustworthy here. A real feed row reads:
        game  'University at Albany vs Holy Cross: Spread'
        teams ['University', 'Albany vs Holy Cross']      <- split on ' at ', not ' vs '
        side  'University'
    so the row's side is a fragment of a team name. Building a bet from it produces
    'University +2.5 (+104)' - not a team, not a bet, and nothing downstream would catch it because
    the number and price are both well formed. The game string is split on ' vs ' instead, which is
    the separator the board actually writes, and the side must match one of those two names exactly."""
    g = str(x.get("game") or "")
    g = g.rsplit(":", 1)[0] if ":" in g else g          # drop the trailing ': Spread'
    parts = [t.strip() for t in g.split(" vs ")]
    return parts if len(parts) == 2 and all(parts) else []


def ncs_bet(x):
    """The bet string for one Kalshi NCAAB spread row, or None when the row cannot be read safely.

    Fail closed on anything unexpected: a side that is not one of the two teams named in the game
    string (catches both the Novig pre-formatted shape and the mis-split row above), a missing line
    or price. A row that is skipped is counted in the log and never guessed at."""
    sd, ln, am = x.get("side"), x.get("line"), x.get("price_american")
    if not sd or ln is None or am is None:
        return None
    if str(sd) not in ncs_teams(x):
        return None
    try:
        return f"{sd} {float(ln):+g} ({int(am):+d})"
    except (TypeError, ValueError):
        return None


def ncs_plays(now):
    """NCAAB SPREADS on Kalshi, selected with the board's own v3 PLAY conditions: alerted 4h+ before
    tip, money still there and not pulled, still PLAY-shaped >= BOARD_CONFIRM_MIN after posting, game
    not started, ONE play per game, at most NCS_MAX_PLAYS a night by alert time.

    The board itself tags every spread DEAD, so this cannot read r["tag"] - it applies the same
    underlying conditions directly. Same downstream path as every other play: books checked, line
    floor (the alert's own line), caps, stacking, positions, live guards. Places money only when
    EXEC_NCS_LIVE is "on" AND live is on; otherwise a dry-run WOULD PLACE."""
    try:
        import board_build as bb
        _, rows, _ = bb.build(upcoming=True)
    except Exception as ex:
        LOG.append(f"board unreadable (ncs): {str(ex)[:60]}")
        return []
    out, seen, skipped = [], set(), 0
    for r in sorted(rows, key=lambda r: r["at"]):
        x = r["x"]
        if (x.get("league") or "") != "NCAAB" or x.get("market") != "spread":
            continue
        if (x.get("book") or "").strip().lower() != NCS_BOOK:
            continue
        if r.get("status") != "still there" or x.get("pulled") or x.get("artifact"):
            continue
        st = iso_t(x.get("start_utc"))
        if not st or st <= now or not r.get("at") or now - r["at"] < timedelta(minutes=BOARD_CONFIRM_MIN):
            continue
        if (x.get("lead_min") or 0) < NCS_MIN_LEAD:
            continue
        bet = ncs_bet(x)
        if not bet:
            skipped += 1
            continue
        p = {"sport": "NCAAB", "game": x.get("game") or "", "bet": bet, "start_utc": x.get("start_utc"),
             "late": False, "source": "ncs", "alert_utc": x.get("alerted_utc"),
             "rules": {"verdict": "AGREE", "gate": None,
                       "reason": "NCS (NCAAB spread, Kalshi, board v3 PLAY conditions)"},
             "ncs_entry": {"alert_utc": x.get("alerted_utc"), "book_key": x.get("book"),
                           "price_after_fee": x.get("price_american"), "alert_price_raw": x.get("price_american"),
                           "point": x.get("line"), "sport": "NCAAB", "bet": None}}
        k = derive_key(p)
        if not k or k in seen:
            continue   # one play per game
        seen.add(k)
        out.append(dict(p, play_key="ncs|" + k))
        if len(out) >= NCS_MAX_PLAYS:
            break
    if skipped:
        LOG.append(f"NCS: {skipped} NCAAB spread row(s) skipped - bet string not readable (never guessed)")
    return out


# ---------------------------------------------------------------- DOGS lane: liquidity underdogs (Peter, 23 Nov)
# Peter, Nov 23 09:08 ET: "ok lets do it lets get it done fast" - ruling 3 of the Nov 23 review.
#
# THE TRIGGER, exactly as reproduced independently by Muse (n128, 76-52, +39.62u, +0.310/play, 95% [+0.117, +0.502],
# liquidity/alerts.json, 23 Oct - 22 Nov, CLV +2.0c):
#   * a LIQ-MAIN print on a bettable venue (Polymarket GLOBAL excluded - not bettable from the US), not an artifact
#   * the FIRST print for that game + market + side (a later print of the same play never qualifies)
#   * priced as an underdog: price_american >= +100
#   * $25,000 <= new_money < $50,000
#   * sharp_agree AND sharp_oppose both empty
#   * market spread or moneyline (totals excluded)
# Honest limits, kept with the code: the slice was found in a search over many slices (best false-discovery q 0.145);
# the moneyline leg alone has an interval that crosses zero ([-0.023, +0.594], n58) - the spreads leg (n70, [+0.086,
# +0.573]) and the combined trigger carry the proof. Spreads and moneylines are REPORTED SEPARATELY (the ledger's
# alert_line is null on a moneyline) and both must be judged before any scaling.
# KILL BAR (Peter): -0.10u/play or worse at 30 LIVE FILLS, judged on verified fill prices - not the alert-price record.
#
# Execution is the path every other lane uses: the alert's own line is the floor, the alert price or better (the
# standing approved tolerance, nothing new), trigger venue first then Novig. Own switch, unit, cap and daily limit, so
# it can never consume another lane's budget. Ships OFF: with EXEC_DOGS_LIVE unset this selects and logs WOULD PLACE
# and places nothing.
DOGS_LIVE = (os.environ.get("EXEC_DOGS_LIVE") or "off").strip().lower() == "on"   # money switch (repo variable; Peter flips it)
DOGS_UNIT = 300.0           # Peter, 25 Nov: "make dogs bot play to win 300 if - and 300 bet total if +",
                            # i.e. the same unit as Lane 1. live_stake already sizes exactly that way
                            # (to WIN the unit at minus money, RISK the unit at plus money), so this is
                            # the only value that changes. In practice Dogs is plus money by definition
                            # (dogs_qualifies needs >= +100), so the minus branch is unreachable here and
                            # this is $300 RISKED per play, up from the $100 pilot unit of 23 Nov.
DOGS_DAILY_RISK = float(os.environ.get("EXEC_DOGS_DAILY_RISK", "") or "800")
# Nov 25 (Peter, DOGS SPEC CHANGE): the price gate allows 2 cents worse than the alert price AFTER FEES,
# at the alert line only, on every book in the Dogs route. Nothing else moves: no other line, no resting
# bid. Execution gate only - fills keep grading against the ALERT price for CLV and the scoreboard.
# Versioned: orders before this change were gated at 0c; every Dogs order row now carries its version.
# Basis: Muse's re-grade of 178 print-price plays, +0.237/play at the print, +0.226 at -2c, CI above 0.
DOGS_TOL_CENTS = 2
DOGS_GATE_VERSION = "dogs-gate-2c-2026-11-25"


def cents_scale(am):
    """An American price on a continuous cent scale: +104 -> 4, +101 -> 1, -101 -> -1, -115 -> -15.
    The inverse of cents_worse(), so cents_scale(a) - cents_scale(cents_worse(a, c)) == c."""
    am = int(am)
    return am - 100 if am >= 100 else am + 100


def dogs_giveback_cents(alert_af, got_af):
    """Cents the order price gives back against the alert, both after fees. Positive = worse than the
    alert, negative = better. None when either is missing. Logging only - never a gate."""
    try:
        return cents_scale(alert_af) - cents_scale(got_af)
    except (TypeError, ValueError):
        return None
DOGS_MAX_PLAYS = int(os.environ.get("EXEC_DOGS_MAX_PLAYS", "") or "8")       # the record ran ~4 qualifying plays a day
DOGS_MAX_AGE_MIN = int(os.environ.get("EXEC_DOGS_MAX_AGE_MIN", "") or "30")  # act on a FRESH print only: no backlog fires
DOGS_MIN_MONEY, DOGS_MAX_MONEY = 25000.0, 50000.0
DOGS_FEED = "liquidity/alerts.json"
DOGS_NOT_BETTABLE = ("polymarket", "polymarket.global", "polymarket_global")
DOGS = {"risk": 0.0, "keys": set(), "known": False}


def dogs_teams(x):
    """The two team names from the GAME STRING (never the row's `teams` field - see ncs_teams for why). The three
    venues write ' vs ' (Kalshi), ' @ ' (Novig) and ' at ' (ProphetX); ' vs ' is tried first so a name that itself
    contains ' at ' ('University at Albany vs Holy Cross') is not split inside the name."""
    g = str(x.get("game") or "")
    g = g.rsplit(":", 1)[0] if ":" in g else g
    for sep in (" vs ", " @ ", " at "):
        parts = [t.strip() for t in g.split(sep)]
        if len(parts) == 2 and all(parts):
            return parts
    return []


def dogs_bet(x):
    """The bet string for one qualifying row, or None when it cannot be read safely (counted, never guessed).
    `line` is the BETTOR'S signed handicap on all three venues (Kalshi 'NOT Air Force wins by over 5.5' -> Wyoming
    line +5.5; Novig 'LAR -3.5' -> -3.5; ProphetX 'Patriots -7' -> -7.0), so a spread is f"{side} {line:+g}".
    The side must be exactly one of the two teams named in the game string."""
    sd, ln, am, mk = x.get("side"), x.get("line"), x.get("price_american"), x.get("market")
    if not sd or am is None or str(sd) not in dogs_teams(x):
        return None
    try:
        if mk == "spread":
            return None if ln is None else f"{sd} {float(ln):+g} ({int(am):+d})"
        if mk == "moneyline":
            return f"{sd} ML ({int(am):+d})"
    except (TypeError, ValueError):
        return None
    return None


def dogs_qualifies(x):
    """The trigger's row conditions (everything except first-print and timing). Pure."""
    try:
        am, nm = x.get("price_american"), float(x.get("new_money") or 0)
    except (TypeError, ValueError):
        return False
    return (x.get("market") in ("spread", "moneyline") and am is not None and am >= 100
            and DOGS_MIN_MONEY <= nm < DOGS_MAX_MONEY
            and not x.get("sharp_agree") and not x.get("sharp_oppose"))


def dogs_select(rows, now):
    """(plays, skipped). rows = every LIQ-MAIN alert dict. First print per game+market+side over ALL bettable
    non-artifact rows decides; only that print can qualify."""
    elig = [x for x in rows if isinstance(x, dict) and not x.get("artifact") and not x.get("close_suspect")
            and str(x.get("book") or "").strip().lower() not in DOGS_NOT_BETTABLE and iso_t(x.get("alerted_utc"))]
    elig.sort(key=lambda x: iso_t(x.get("alerted_utc")))
    first = {}
    for x in elig:
        first.setdefault((str(x.get("game")).lower(), x.get("market"), str(x.get("side")).lower()), x)
    out, seen, skipped = [], set(), 0
    for x in first.values():
        if not dogs_qualifies(x):
            continue
        at, st = iso_t(x.get("alerted_utc")), iso_t(x.get("start_utc"))
        if not st or st <= now or at > now or now - at > timedelta(minutes=DOGS_MAX_AGE_MIN):
            continue
        bet = dogs_bet(x)
        if not bet:
            skipped += 1
            continue
        p = {"sport": x.get("league") or "", "game": x.get("game") or "", "bet": bet, "start_utc": x.get("start_utc"),
             "late": False, "source": "dogs", "alert_utc": x.get("alerted_utc"),
             "rules": {"verdict": "AGREE", "gate": None,
                       "reason": "DOGS (liquidity dog +100, $25-50k print, no sharp tag, spread/ML)"},
             "dogs_entry": {"alert_utc": x.get("alerted_utc"), "book_key": x.get("book"),
                            "price_after_fee": x.get("price_american"), "alert_price_raw": x.get("price_american"),
                            "point": x.get("line") if x.get("market") == "spread" else None,
                            "sport": x.get("league"), "bet": None, "dogs_market": x.get("market")}}
        k = derive_key(p)
        if not k:
            skipped += 1
            continue
        if k in seen:
            continue
        seen.add(k)
        out.append(dict(p, play_key="dogs|" + k))
        if len(out) >= DOGS_MAX_PLAYS:
            break
    return out, skipped


def dogs_plays(now):
    """Liquidity underdogs (see the block above). Same downstream path as every other play. Places money only when
    EXEC_DOGS_LIVE is "on" AND live is on; otherwise a dry-run WOULD PLACE."""
    try:   # LIQ-MAIN only: the record was measured on this feed. board_build.load() also reads LIQ-EXTRA (NCAAB,
        # tennis, MLB), which the trigger was never tested on, so it is not used here.
        with open(DOGS_FEED) as fh:
            a = json.load(fh)
        rows = a if isinstance(a, list) else (a.get("alerts") or [])
    except Exception as ex:
        LOG.append(f"liquidity feed unreadable (dogs): {type(ex).__name__}")
        return []
    out, skipped = dogs_select(rows, now)
    if skipped:
        LOG.append(f"DOGS: {skipped} qualifying row(s) skipped - bet string not readable (never guessed)")
    try:
        out = out + dogs_pending_plays(now, {p["play_key"] for p in out})
    except Exception as ex:   # the fresh triggers above are never lost to a pending-store problem
        LOG.append(f"DOGS pending unreadable: {type(ex).__name__}")
    return out


# Nov 28: "12k|" added WITH its producer, in the same commit. Without the prefix, same_bet and
# opp_bet split a "12k|..." key into 5 fields, fail the len != 4 check and return False on every
# comparison - both duplicate guards blind, which lane_strip's own note below calls "two vigs for a
# guaranteed loss". A review proved exactly that before this entry existed.
LANE_PREFIXES = ("rule|", "board|", "r1|", "lane2|", "ncs|", "dogs|", "12k|", "bm1|", "misprice|")   # every lane that stamps its own play_key


def lane_strip(k):
    """A play key with its lane prefix removed. ONE definition, used by every key comparison and
    by LIVEKEYS.

    Nov 12 (Peter, money): R1 placed the SAME NCAAF under three times (ebe82a72, 510a30b6,
    adade61d). Both duplicate guards were blind to it and for two different reasons.

      1. LIVEKEYS stores row["key"], which is play_key - "r1|NCAAF|...". The guard tests
         derive_key(p), which has NO lane prefix. Exact match could never hit.
      2. same_bet and opp_bet stripped only ("board|", "rule|"). An "r1|" key therefore split
         into 5 fields, failed the len(a) != 4 check and returned False on every comparison.

    R1 went live Nov 11 and the prefix list was never updated; lane2 was missing too. board
    survived only because its prefix happened to be in that tuple. opp_bet being blind is worse
    than the duplicate: it would let a lane take the OTHER side of a game it already holds, two
    vigs for a guaranteed loss.

    test_lane_keys.py reads the source for every play_key="<lane>|" and asserts it is in
    LANE_PREFIXES, so adding a lane cannot leave a guard blind again."""
    k = str(k or "")
    for pre in LANE_PREFIXES:
        if k.startswith(pre):
            return k[len(pre):]
    return k


def same_bet(k1, k2):
    """Same bet from two lanes despite different game spellings ('Hawks vs. Hornets' / 'Atlanta Hawks @ Charlotte Hornets'):
    same league, market and side, and each team of one shares a name word with a team of the other."""
    try:
        a = lane_strip(k1).split("|")
        b = lane_strip(k2).split("|")
        if len(a) != 4 or len(b) != 4 or a[0] != b[0] or a[2] != b[2]:
            return False
        ta, tb = lm.split_teams(a[1]) or (), lm.split_teams(b[1]) or ()
        if len(ta) != 2 or len(tb) != 2:
            return False
        sa, sb = [lm.toks(x, a[0]) for x in ta], [lm.toks(x, a[0]) for x in tb]
        if not all(any(x & y for y in sb) for x in sa):
            return False
        if a[2] == "total":
            return a[3] == b[3]
        return bool(lm.toks(a[3], a[0]) & lm.toks(b[3], a[0]))
    except Exception:
        return False


def opp_bet(k1, k2):
    """Nov 3 (Peter 2:51 PM: "if a bet is in and the other side comes in, the 2nd bet does not get played"): k2 is the OTHER
    side of k1's game and market (totals: OVER vs UNDER; spreads / moneylines: the other team), across any lane."""
    try:
        a = lane_strip(k1).split("|")
        b = lane_strip(k2).split("|")
        if len(a) != 4 or len(b) != 4 or a[0] != b[0] or a[2] != b[2]:
            return False
        ta, tb = lm.split_teams(a[1]) or (), lm.split_teams(b[1]) or ()
        if len(ta) != 2 or len(tb) != 2:
            return False
        sa, sb = [lm.toks(x, a[0]) for x in ta], [lm.toks(x, a[0]) for x in tb]
        if not all(any(x & y for y in sb) for x in sa):
            return False
        if a[2] == "total":
            return {a[3], b[3]} == {"OVER", "UNDER"}
        return not (lm.toks(a[3], a[0]) & lm.toks(b[3], a[0]))
    except Exception:
        return False


def derive_key(p):
    """No play_key (e.g. a raw alerts.json entry): sport|game|market|side, so repeat alerts on one play count once."""
    try:
        teams = lm.split_teams(p.get("game") or "")
        mt, sd, _, _ = bc.parse_bet(p.get("bet") or "", teams, (p.get("sport") or "").upper()) if teams else (None, None, None, None)
        if not mt or sd is None:
            return None
        side = sd if isinstance(sd, str) else teams[sd]
        return f"{(p.get('sport') or '').upper()}|{p.get('game')}|{'side' if mt in ('spread', 'moneyline') else mt}|{side}"
    except Exception:
        return None


def load_feed():
    try:
        with open("alerts.json") as f:
            return json.load(f).get("alerts") or []
    except Exception:
        return []


def feed_entry(p, feed):
    """The alerts.json entry (first alert per game/market/side) for a play, matched on sport|game|market|side."""
    k = derive_key(p)
    if not k:
        return None
    for a in feed:
        if a.get("game") == p.get("game") and derive_key(a) == k:
            return a
    return None


def iso_t(x):
    try:
        return datetime.fromisoformat((x or "").replace("Z", "+00:00"))
    except Exception:
        return None


LIVE_UNIT = 100.0   # Dec 14 (Peter: Lane 1 300 -> 100, a decaying lane kept live at a third of the size). Was 300: phase-1 live unit, to win (Oct 28, Peter: $50 -> $200; Nov 9, Peter: $200 -> $300. Same basis:
                    # to-win on minus, risk on plus. The $415 per-order cap and $2,250 daily stop moved with it - at
                    # $300 to win, -130 risks $390, which the old $275 cap would have refused on every minus-money order.
MIN_ORDER = 50.0    # Oct 28: smallest order / routing remainder worth placing (was $5)
# Nov 13 (Peter): TAKE + POST. "TAKE available liquidity immediately at an acceptable after-fee
# price, even when less than $50 is available", then POST the unfilled remainder as a resting bid.
#
# MIN_ORDER was the ONLY thing stopping that: the take/remainder logic already existed and already
# sized the remainder from CONFIRMED fills (live_remainder's `rem = target - got - sum(_got(o))`,
# and rest_wanted's lv["rest_risk"]). A $50 floor refused the whole play instead - Peter's 9:31 R1
# alert, "ProphetX ladder can't cover $50+ at the alert number (have $37.00)", would have taken $37
# and rested $187.
#
# $5 is Peter's choice (Nov 13) and the documented pre-Oct-28 value: low enough to take that $37,
# high enough to avoid dust. It does NOT override a VENUE's own minimum - Kalshi and Polymarket US
# keep their contract-count checks below, and a venue that rejects a small order still reports the
# rejection rather than silently dropping it.
#
# This is an execution-method change only. Which plays qualify is untouched: every price, line-value,
# cap, liquidity-quality, risk-limit, duplicate and STOP/GO gate runs exactly as before.
MIN_TAKE = float(os.environ.get("EXEC_MIN_TAKE", "") or "5")
# DELIBERATELY NOT APPLIED TO THE LADDER WALK. best_level()'s slip bound may be extended while the
# walk is still short of MIN_ORDER, because a sub-minimum order used to lose the play outright and
# a worse price was better than nothing. Re-pointing that at MIN_TAKE changed which PRICE is taken -
# test_price_first caught it immediately: the guard stopped extending at -115 instead of -130 - and
# Peter's instruction was "preserve existing pricing, line-value, odds caps". So the walk keeps
# MIN_ORDER and only the REFUSAL floors move. TAKE + POST needs the floors, not the price rule.
# Nov 11 (Peter): "BEST PRICE FIRST, NOT MAXIMUM DOLLARS FILLED." How much worse than the BEST
# available qualifying level the size walk may go, in probability cents. 0 = best-priced depth only;
# the stake shrinks to what is there rather than paying up to fill the unit. This is a ceiling on
# slippage WITHIN a venue's ladder - it does not touch eligibility (PX_TOL_CENTS), the -130 cap, the
# bet-only-at floor or the venue ranking. Repo VARIABLE EXEC_BEST_SLIP_CENTS if it ever needs loosening.
BEST_SLIP = max(0.0, float(os.environ.get("EXEC_BEST_SLIP_CENTS") or 0)) / 100.0
# Nov 11: how many plays are probed at once to warm the cache. Bounded because ProphetX serialises
# behind _PX_PACE (1 request/1.1s) whatever the concurrency, so more workers buy nothing on that
# venue and only add load to the other three. Repo VARIABLE EXEC_PREFETCH_WORKERS.
PREFETCH_WORKERS = max(1, min(8, int(os.environ.get("EXEC_PREFETCH_WORKERS") or 4)))

# BOARD v3 / LIQ-BOT CONTROLLED PILOT UNIT (Peter, 11 Nov, written approval). Its own unit, so Lane 1
# is untouched at $300. Same to-win/risk asymmetry as Lane 1: minus money sizes to WIN the unit,
# plus money RISKS it. Every sizing helper below takes `unit` and DEFAULTS TO LIVE_UNIT, so every
# pre-existing Lane 1 call site is byte-for-byte unchanged in behaviour.
BOARD_UNIT = 200.0   # Dec 14 (Peter): Board V4 back to 200 (300 not yet earned, n=25)


def bm1_unit(p):
    """Dec 14 (Peter): BM1 totals size at BM1_UNIT, NHL moneylines at BM1_NHL_ML_UNIT."""
    try:
        k = (derive_key(p or {}) or "").split("|")
        return BM1_NHL_ML_UNIT if (p.get("sport") or "").upper() == "NHL" and len(k) > 2 and k[2] == "side" else BM1_UNIT
    except Exception:
        return BM1_UNIT


def live_unit(lv, lane):
    """The unit a live order was sized from: a BM1 order carries its own (market-specific) unit; every other lane is its lane unit."""
    if (lv or {}).get("lane") == "bm1" and (lv or {}).get("unit"):
        return float(lv["unit"])
    return unit_for(lane)


def unit_for(lane):
    """The live unit for a lane. The board pilot ($200), R1 ($200) and NCS ($200) differ; everything
    else is Lane 1's unit."""
    l = str(lane or "")
    return (BOARD_UNIT if l == "board" else R1_UNIT if l == "r1" else NCS_UNIT if l == "ncs"
            else DOGS_UNIT if l == "dogs" else K12_UNIT if l == "12k" else BM1_UNIT if l == "bm1"
            else MISPRICE_UNIT if l == "misprice" else LIVE_UNIT)


LANE_NAME = {"board": "BOARD V4", "r1": "R1", "lane2": "LANE 2", "rules": "LANE 1", "ncs": "NCS", "dogs": "DOGS", "12k": "12K", "bm1": "BM1", "misprice": "MISPRICE"}

# Nov 12 (Peter): "Remove suggestions to place held bot orders manually unless there is an explicit
# safe handoff that prevents automated retries." The handoff EXISTS - a "Bets manual" note, which
# read_manual() ingests and which then blocks the bot from betting that side OR the opposite one.
# The messages just never said so, which is how the Nov 11 Lakers/Bucks Under became a position the
# registry did not know about: placed by hand, never logged, so the bot kept treating the play as
# open. Every invitation to place by hand now carries the handoff that makes it safe.
MANUAL_HANDOFF = ('If you place it by hand, log it as a \'Bets manual\' note (MANUAL: {"sport": .., "game": "Away @ Home", "bet": "Under 225.5 (-110)", "book": ..}) or the bot cannot see it and may bet the same or the opposite side.')


BOARD_REASON_CODES = (
    # (primary category, substrings that identify it). Order matters: first match wins, so the
    # categories stay MUTUALLY EXCLUSIVE and a row is counted exactly once.
    ("lane/route OFF", ("not switched on",)),
    ("per-lane/global cap", ("play cap", "daily risk limit", "daily stop", "exposure unknown")),
    ("position/claim stacking", ("already sent for this bet", "other side of this game",
                                 "with Peter's manual bet")),
    ("V4 confirmation not met", ("Board V4:",)),
    ("no venue/book at alert line", ("no live book has the alert number",)),
    ("after-fee price unacceptable", ("after-fee", "price worse", "deadband")),
    ("insufficient available liquidity", ("liquidity", "no depth", "avail")),
    ("cutoff/timing", ("late", "started", "cutoff")),
    ("failed dispatch/venue error", ("error", "refused", "failed")),
)


V4_SUBREASONS = (
    # Peter, Nov 22: break the V4 failures down so a second investigation is not needed after the
    # next Board session. Matched against board_v4()'s OWN reason text, first match wins, so the
    # sub-categories are mutually exclusive and a row is counted once. Counts only: the source
    # strings carry book names and sizes and NONE of that is emitted.
    ("missing second-book confirmation", ("no second-book confirmation",)),
    ("second-book evidence missing or unreadable", ("evidence missing", "no evidence row",
                                                    "evidence unreadable", "no source alert")),
    ("second book not independent or not a known book", ("not an independent known book",)),
    ("insufficient depth", ("__depth__",)),          # decided numerically below, not by text
    ("not the heavier side", ("heavier false",)),
    ("second book on a different line", ("same line false",)),
)


def board_v4_subreason(text):
    """One mutually-exclusive sub-category for a V4 failure, or None when it matches nothing.

    None means UNKNOWN and is NEVER imputed into a category. The composite failure string carries
    size, heavier-side and same-line together, so depth is decided on the NUMBER rather than on
    wording: `size 5000, heavier True, same line True` is a depth failure, and the same string with
    a passing size is not. A price-range failure shares that branch without printing the price, so
    it is not separable here and falls to UNKNOWN rather than being attributed to depth."""
    t = str(text or "").lower()
    if "no second-book confirmation" in t:
        return "missing second-book confirmation"
    if any(n in t for n in ("evidence missing", "no evidence row", "evidence unreadable", "no source alert")):
        return "second-book evidence missing or unreadable"
    if "not an independent known book" in t:
        return "second book not independent or not a known book"
    m = re.search(r"size\s+(\d+(?:\.\d+)?)", t)
    if m:
        try:
            if float(m.group(1)) < BOARD_V4_MIN:
                return "insufficient depth"
        except ValueError:
            pass
    if "heavier false" in t or "heavier none" in t:
        return "not the heavier side"
    if "same line false" in t:
        return "second book on a different line"
    return None


def board_refusal_histogram(results):
    """COUNTS ONLY. Why Board PLAY candidates in THIS RUN did not become orders.

    Peter, Nov 22, approved after the fill-rate question: 68 live-period Board PLAY calls produced
    25 fills, and nothing in the public record said why the other 43 did not convert. The per-play
    reasons live in the private lane report; the public Actions log prints counts only, so this
    prints counts only - no game, line, price, stake, play key or balance ever appears here.

    REPORTING ONLY. It reads `results` after every decision has already been made and returns
    strings. It cannot trade, cannot write, and cannot change an order outcome: nothing in this
    function assigns to a play, a live dict, a gate or a store.

    WHAT THIS COUNTS, EXACTLY. Decision ATTEMPTS in one run, not distinct Board calls. The executor
    re-scans an open candidate on every pass, so one call can be counted on many runs. Run counts
    must NEVER be summed into the 43 - they would double-count the same call. The line says so.

    UNKNOWN IS NEVER IMPUTED. A row whose reason text matches no category is counted UNKNOWN / NOT
    OBSERVED and left there. A resting order is never called expired without terminal evidence, so
    there is no "expired" category: posted-and-unfilled is only claimed where the record says so."""
    rows = [r for r in results if (r.get("play") or {}).get("source") == "board"]
    if not rows:
        return []
    primary, secondary, filled, rested = {}, {}, 0, 0
    v4sub = {}
    for r in rows:
        lv = r.get("live") or {}
        if not lv.get("go"):
            bv = (r.get("play") or {}).get("board_v4") or {}
            if bv.get("ok") is False:
                sub = board_v4_subreason(bv.get("why"))
                k = sub or "UNKNOWN / NOT OBSERVED"
                v4sub[k] = v4sub.get(k, 0) + 1
        if lv.get("go"):
            filled += 1          # a decision to send, not a confirmed fill - named as such below
            continue
        if ((lv.get("rest") or {}).get("status")) == "placed":
            rested += 1
            continue
        whys = [str(w) for w in (lv.get("why") or [])]
        if not whys:
            primary["UNKNOWN / NOT OBSERVED"] = primary.get("UNKNOWN / NOT OBSERVED", 0) + 1
            continue
        hit = None
        for cat, needles in BOARD_REASON_CODES:
            if any(n.lower() in whys[0].lower() for n in needles):
                hit = cat
                break
        primary[hit or "UNKNOWN / NOT OBSERVED"] = primary.get(hit or "UNKNOWN / NOT OBSERVED", 0) + 1
        for w in whys[1:]:       # NON-ADDITIVE: a row can contribute several of these
            for cat, needles in BOARD_REASON_CODES:
                if any(n.lower() in w.lower() for n in needles):
                    secondary[cat] = secondary.get(cat, 0) + 1
                    break
    out = ["BOARD NON-CONVERSION (counts only; THIS RUN's decision attempts, NOT distinct calls -",
           " do not sum across runs, one open call is re-scanned every pass)",
           f"  candidates seen this run: {len(rows)}   sent to order: {filled}   resting placed: {rested}"]
    for cat, n in sorted(primary.items(), key=lambda kv: -kv[1]):
        out.append(f"    {cat}: {n}")
    if v4sub:
        out.append(f"  V4 failures by sub-reason (gate {'ON' if BOARD_V4 else 'OFF - logged only'}; "
                   "mutually exclusive; counts every candidate whose V4 evidence failed, which is")
        out.append("   NOT the same set as the V4 primary category above - a row can fail V4 and be")
        out.append("   refused first for another reason):")
        for cat, n in sorted(v4sub.items(), key=lambda kv: -kv[1]):
            out.append(f"    {cat}: {n}")
        out.append("    (a price-range failure is not separable from the same evidence string and "
                   "falls to UNKNOWN, never to depth)")
    if secondary:
        out.append("  secondary reasons (NON-ADDITIVE - a row may contribute more than one):")
        for cat, n in sorted(secondary.items(), key=lambda kv: -kv[1]):
            out.append(f"    {cat}: {n}")
    out.append("  HISTORICAL REASONS UNKNOWN for the 43 live-period calls that did not convert "
               "before this instrumentation existed; no split is inferred for them.")
    return out


def k12_display_unit():
    """DISPLAY ONLY (Dec 18, Peter). The 12K unit shown in the report header and lane table. 12K v2/v3 size each play from
    its own unit (p["k12_unit"], from k12_tier: $100 flat - and NHL $100 - while EXEC_12K_V2_FLAT is on), so showing the
    legacy K12_UNIT ($200, the ORIGINAL 12K) misstated the current lane. Never used for sizing: K12_UNIT and unit_for()
    are unchanged. With the tier gradient on (flat off) T1 is $100 and the label names the higher tiers."""
    if not K12_V2:
        return K12_UNIT, f"${K12_UNIT:,.0f}"
    if K12_V2_FLAT:
        return 100.0, "$100"
    return 100.0, "$" + "/".join(f"{u:,.0f}" for _t, _b, u in sorted(K12_V2_TIERS)) + " by tier"


def lane_report(results):
    """Nov 11 (Peter): separate performance reporting per lane. Each live lane has its OWN unit,
    play cap and daily risk limit, so one combined number hides which lane is near its ceiling.
    Report only - nothing here feeds a decision. Private email, so dollars are fine; the public
    Actions log still prints counts only."""
    out = ["LANES (this run; today's exposure is ET-day, from the ledger registry)"]
    for lane, name, unit, cap, lim, store, on in (
            ("rules", "Phase 1", LIVE_UNIT, None, None, None, px_live.LIVE),
            ("board", ("Board v4" if BOARD_V4 else "Board v3"), BOARD_UNIT, BOARD_MAX_PLAYS, BOARD_DAILY_RISK, BOARD, BOARD_LIVE),   # Nov 17: the per-lane report names the rule that is deciding
            ("r1", "R1", R1_UNIT, R1_MAX_PLAYS, R1_DAILY_RISK, R1, R1_LIVE),
            ("ncs", "NCS (NCAAB spreads)", NCS_UNIT, NCS_MAX_PLAYS, NCS_DAILY_RISK, NCS, NCS_LIVE),
            ("dogs", "DOGS (liquidity dogs)", DOGS_UNIT, DOGS_MAX_PLAYS, DOGS_DAILY_RISK, DOGS, DOGS_LIVE),
            # Nov 28: 12K. Absent, this lane placed and rested with NO LINE in the per-lane report -
            # live and unwatched, which is the condition strategy_registry's own note warns about.
            ("12k", "12K (NFL three-book ML depth)", k12_display_unit()[0], K12_MAX_PLAYS, K12_DAILY_RISK, K12, K12_LIVE),
            ("bm1", "BM1 (Board + Move, fair or better)", BM1_UNIT, BM1_MAX_PLAYS, BM1_DAILY_RISK, BM1, BM1_LIVE)):
        if lane == "12k" and K12_V2:
            name = ("12K v3 NFL" if K12_V3 else "12K v2 NFL") + (" + NHL (caps shown are NFL's; NHL's are listed below)" if K12_NHL else "")
        rs = [r for r in results if (r.get("play") or {}).get("source") == lane
              or (lane == "rules" and (r.get("play") or {}).get("source") in (None, "muse", "rules"))]
        placed = [r for r in rs if ((r.get("live") or {}).get("order") or {}).get("status") == "placed"]
        rested = [r for r in rs if ((r.get("live") or {}).get("rest") or {}).get("status") == "placed"]
        _ulab = k12_display_unit()[1] if lane == "12k" else f"${unit:,.0f}"
        line = (f"  {name}: {'LIVE' if on else 'OFF'} | unit {_ulab} | {len(rs)} play(s) this run, "
                f"{len(placed)} placed, {len(rested)} rested")
        if store is not None:
            line += ("  |  today: " + (f"{len(store['keys'])}/{cap} plays, ${store['risk']:,.2f}/${lim:,.0f}"
                                       if store["known"] else "exposure UNKNOWN (fail closed)"))
        out.append(line)
        if lane == "12k" and K12_V2 and K12_NHL:   # Dec 12: NHL has its own caps - show them, never folded into NFL's
            out.append("  12K v2 NHL caps today: " + (f"{len(K12N['keys'])}/{K12_NHL_MAX_PLAYS} plays, ${K12N['risk']:,.2f}/${K12_NHL_DAILY_RISK:,.0f}"
                                                      if K12N["known"] else "exposure UNKNOWN (fail closed)"))
    out.append(f"  Global stop (all lanes together): ${px_live.DAILY_STOP:,.0f}; per-order guard "
               f"${px_live.MAX_ORDER:,.0f}. Each lane's own limit applies ON TOP of it.")
    return "\n".join(out)


def lane_from_key(k):
    """Display lane for a stored play_key. Nov 13 (Peter): Novig fill reports carried no lane.

    Board and R1 keys are lane-prefixed ("board|NBA|...", "r1|NCAAB|..."); a Phase 1 key is not, so
    an unprefixed key is LANE 1 - the same default lane_of() uses, and an UNLABELLED notification
    is exactly what Peter asked to stop seeing on Nov 11."""
    head = str(k or "").split("|")[0].strip().lower()
    return LANE_NAME.get(head, LANE_NAME["rules"])


def lane_lookup(play_keys, with_keys=False):
    """{unprefixed key: LANE NAME} resolved from the registry, or (names, full_keys) with with_keys.

    Nov 19: with_keys also returns {unprefixed key: the FULL lane-prefixed key}, which the delayed
    Novig report needs to compute the same play id the trigger and order stages use. It is opt-in
    because the one-argument contract is relied on by callers outside this module.

    Nov 13 (Peter, "STILL SAYS LANE 1"). lane_from_key cannot work on a Novig fill report, and my
    earlier fix that used it was wrong for a reason the key itself hides: book_live.novig_place
    dispatches derive_key(p), which is sport|game|market|side with NO lane prefix, so the runner's
    snapshot row never carries a lane and lane_from_key could only ever answer its default,
    LANE 1. That is why a refusal - reported cloud-side, where the lane is known - says [R1] while
    the fill for the same lane says [LANE 1].

    The registry does store the lane-prefixed key, so the lane is recovered here by matching on
    lane_strip. A base key that resolves to TWO different lanes is left unresolved rather than
    guessed: the caller then falls back to the default, which is the honest answer.
    """
    want = {lane_strip(str(k)) for k in play_keys if k}
    _empty = ({}, {}) if with_keys else {}
    if not want or not registry.enabled():
        return _empty
    try:
        rs = registry.rows() or []
    except Exception:
        return _empty
    found, keys, clash = {}, {}, set()
    for r in rs:
        k = str(r.get("key") or "")
        base = lane_strip(k)
        if base not in want:
            continue
        head = k.split("|")[0].strip().lower()
        if head not in LANE_NAME:
            continue                       # an unprefixed twin says nothing about the lane
        if found.get(base, LANE_NAME[head]) != LANE_NAME[head]:
            clash.add(base)
        found[base] = LANE_NAME[head]
        keys[base] = k                     # Nov 19: the FULL lane-prefixed key, for the play id
    names = {k: v for k, v in found.items() if k not in clash}
    return (names, {k: v for k, v in keys.items() if k not in clash}) if with_keys else names


# ---------------------------------------------------------------- ONE LANE ONLY (Peter, Dec 24 10:47 AM: "i want to make sure
# this is the only thing on"). EXEC_LIVE is the master switch for EVERY lane, and Board, 12K, BM1 and Lane 1 still have their own
# switches ON - so turning it on for MISPRICE would restart all of them. The committed file LIVE_ONLY_LANE names the one lane
# that may send an order. Every other lane is refused where it decides AND again at each function that sends. FAILS CLOSED: file
# missing, empty or unreadable -> no lane at all. No workflow may pass EXEC_ONLY_LANE (test_only_lane.py); it is for the tests.
def only_lane():
    v = (os.environ.get("EXEC_ONLY_LANE") or "").strip()
    if v:
        return v
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "LIVE_ONLY_LANE")) as f:
            return f.read().strip().lower() or "none"
    except Exception:
        return "none"


def only_lane_why(r):
    """Why this play's lane may not send an order, or None. "*" (tests only) allows every lane."""
    o = only_lane()
    lane = lane_of(r)
    src = str((r.get("play") or {}).get("source") or "rules")
    if o == "*" or (lane == o and src == o):
        return None
    return f"LOCKED: only {o.upper()} may bet live (LIVE_ONLY_LANE; Peter, Dec 24) - {lane} is off"


def lane_of(r):
    """The lane a result belongs to. Phase 1 is the default: its plays carry no lane marker, and an
    UNLABELLED notification is exactly what Peter asked to stop seeing (Nov 11)."""
    lv, src = (r.get("live") or {}), str((r.get("play") or {}).get("source") or "")
    return str(lv.get("lane") or "") or (src if src in LANE_NAME else "rules")


def lane_tag(r):
    """'[R1] ' / '[BOARD V4] ' / '[LANE 1] ' - which lane fired, on EVERY notification.

    Nov 17 (Peter: "telegram should read v4 not v3 i got a fill"). LANE_NAME stays the canonical lane -> name map,
    which other modules check against; only the message Peter reads names the rule that actually decided the play.
    With EXEC_BOARD_V4 on, a second-book confirmation is required and V3 is a shadow record, so "[BOARD V4]" on a
    fill credits a rule that did not place it. Label only: lane key, play key, caps, risk accounting and the ledger
    are unchanged."""
    lane = lane_of(r)
    if lane == "board" and BOARD_V4:
        return "[BOARD V4] "
    _p = (r or {}).get("play") or {}
    if lane == "12k" and _p.get("k12_v2"):   # Dec 12 (Peter: "I want to know if it will be t1 t2 t3. On the alert")
        return K12_NHL_TAG() if k12_league(_p) == "NHL" else f"[12K {'v3' if _p.get('k12_v3') else 'v2'} NFL T{_p.get('k12_tier')}] "
    return f"[{LANE_NAME.get(lane, 'LANE 1')}] "


def prior_hold(p):
    """None when the journal shows no live order for this play; else the ET time of the first one
    ("10:01 AM"), or "" when it is known to be held but the time is not. Nov 12 (Peter): a HELD message
    for a play already filled read like a fresh play to place by hand. Reads the ledger rows this run
    parsed, else the private registry; best-effort, never raises."""
    try:
        key = derive_key(p) or p.get("play_key") or ""
        rows = list(LEDGER_ROWS)
        if not rows and registry.enabled():
            rows = registry.rows() or []
        best = None
        for row in rows:
            k = row.get("key") or ""
            if not k or not (lane_strip(k) == lane_strip(key) or same_bet(k, key)):
                continue
            los = [row.get("live_order") or {}, row.get("live_rest") or {}] + [x or {} for x in (row.get("live_more") or [])]
            if any(l.get("status") == "placed" and l.get("order_id") for l in los):
                t = str(row.get("decided_utc") or "")
                if t and (best is None or t < best):
                    best = t
                elif best is None:
                    best = ""
        if best is None and (key in LIVEKEYS or any(same_bet(key, k) for k in LIVEKEYS)):
            best = ""
        if best:
            best = datetime.fromisoformat(best.replace("Z", "+00:00")).astimezone(lm.ET).strftime("%-I:%M %p")
        return best
    except Exception:
        return None


def live_play_alert(r):
    """Nov 11 (Peter): R1 is a LIVE BOT LANE, so its qualifying plays must reach the phone like
    Phase 1's do. R1's own signal alerts are MUTED upstream by the non-Top-25 filter
    (NCAAF_TOP25=filter), so without this the only R1 notification was the fill - Peter would see
    money move before he saw the play.

    Fires once per play, at the moment the lane has decided to bet and the order is about to go in.
    Deduped across runs for free: already_handled() greps Gmail for the play's pid, every run email
    carries it, so a play is never processed - or alerted - twice. Non-qualifying signals are
    untouched and stay muted; this is not a paper-alert firehose.

    Carries game, bet, line, after-fee alert odds, exchange and the PROPOSED stake. push() sends
    ntfy and mirrors to Telegram once, so there is exactly one message per channel."""
    p, lv = r.get("play") or {}, (r.get("live") or {})
    # Nov 11 (Peter, "retry"): a retried play must not re-alert. A refusal now leaves the play new
    # so the next run re-evaluates it, which without this would send an identical LIVE PLAY message
    # every few minutes until tip-off - around a hundred for an evening game. The xrty token written
    # by the refusing run is looked up in the SAME batched search as the xpid tokens, so suppression
    # costs no extra round trip. If the map is unavailable the alert still goes out: being told
    # twice is the right failure, being told nothing is not.
    if p.get("play_key") and any(SEEN["tok"].get(retry_tok(k)) for k in handled_keys(p)):
        return
    # Nov 12 (Peter): a re-alert of the SAME play must say so. Louisiana Under 48.5 sent the identical
    # LIVE PLAY three times (one play, three attempts) and read as three plays. The count lives in the
    # private store (bump_streak outlives the run); no store = no label, never a blocked alert.
    # Nov 13 (Peter): "qualifying plays found while STOP is active are labeled QUALIFYING PLAY -
    # BOT PAUSED, not executable LIVE PLAY" and "do not count paused attempts as failed fills".
    #
    # A paused pass cannot place anything, so announcing "LIVE PLAY ... proposed stake $312" states
    # an intention the bot cannot carry out - and bumping the attempt counter turns five refusals
    # the bot was never allowed to attempt into "attempt 5, previous attempt did not fill". On the
    # Nov 13 Knicks/Pacers play that produced four such alerts in six minutes. The pause is read
    # live rather than from the latch alone, so a STOP sent mid-run is still seen.
    paused, pause_why = False, ""
    try:
        _s, _ = px_live.stop_state()
        if _s in ("STOP", "UNKNOWN"):
            paused = True
            _pk = px_live.PAUSE.get("kind")
            pause_why = ("AUTOMATIC SAFETY PAUSE: " + (px_live.PAUSE.get("reason") or "safety condition tripped")
                         if _pk == "auto" else
                         "the STOP switch could not be read (fail closed)" if _s == "UNKNOWN" else
                         "USER STOP is active")
    except Exception:
        paused, pause_why = False, ""
    attempt = None
    try:
        if registry.enabled() and not paused:   # a paused pass is not an attempt
            attempt = registry.bump_streak("att:" + hashlib.sha1((derive_key(p) or p.get("play_key") or "").encode()).hexdigest()[:12])
    except Exception:
        attempt = None
    again = attempt is not None and attempt >= 2
    e = r.get("entry") or {}
    af = e.get("price_after_fee")
    bk = lv.get("book") or "?"
    body = "\n".join(x for x in [
        ("BOT IS BETTING THIS - nothing for you to do." if p.get("source") == "bm1" and not paused else ""),
        ("\n".join(bm1_block(p, r, f"NO PLAY - {pause_why}" if paused else (
            f"BOT ORDER GOING IN - {BOOK_NAME.get(bk, bk)}"
            + (f" at {int(lv['am']):+d} after fees" if lv.get("am") is not None else "")
            + (f" ({lv['bm1_tier']})" if lv.get("bm1_tier") else ""))))
         if p.get("source") == "bm1" else ""),
        (f"SAME PLAY \u2014 attempt {attempt}, previous attempt did not fill." if again else ""),
        f"{p.get('sport') or ''} {p.get('game') or ''}".strip(),
        p.get("bet") or "",
        (f"alert {int(af):+d} after fees" if af is not None and p.get("source") != "bm1" else ""),
        (f"routing to {BOOK_NAME.get(bk, bk)} at {int(lv['shown']):+d}"
         f" ({int(lv['am']):+d} after fees)" if lv.get("shown") is not None and lv.get("am") is not None
         else f"routing to {BOOK_NAME.get(bk, bk)}"),
        (f"line {fmt_line('total' if ' Over ' in f" {p.get('bet') or ''} " or ' Under ' in f" {p.get('bet') or ''} " else 'spread', lv['line'])}"
         if lv.get("line") is not None else ""),
        (f"proposed stake ${float(lv['risk']):,.2f}"
         + (f" to win ${float(lv['to_win']):,.2f}" if lv.get("to_win") else "") if lv.get("risk") else ""),
        ("PARTIAL expected: depth is short of the full stake" if lv.get("partial") else ""),
        (f"NOTHING WILL BE PLACED - {pause_why}. This is a qualifying opportunity, not an order."
         if paused else "Send STOP on ntfy to pause."),
    ] if x)
    if p.get("source") == "bm1":   # Dec 7 (Peter): the status heading leads
        push(f"{BM1_HEAD['none'] if paused else BM1_HEAD['working']}: BM1 {(p.get('bet') or '').split(' (')[0][:50]}"
             + (" (bot paused)" if paused else ""), body)
    else:
        push(f"{lane_tag(r)}"
             + ("QUALIFYING PLAY \u2014 BOT PAUSED: " if paused
                else f"{'SAME PLAY - attempt ' + str(attempt) + ': ' if again else ''}LIVE PLAY: ")
             + f"{(p.get('bet') or '')[:50]}", body)   # mirror=True: one ntfy, one Telegram
    # Nov 13 (Peter, item 3): remember that THIS play has been pre-announced, so the resting
    # remainder of the same play does not announce it a second time.
    try:
        PRE_ALERTED.add(derive_key(p) or p.get("play_key") or "")
    except Exception:
        pass


def refusal_first(r, reason):
    """True the first time this play is refused for this KIND of reason. Nov 12 (Peter, Telegram audit): a
    refused play is retried every run (about 5 min) and ORDER REFUSED went out every time - the same
    message dozens of times for one play. Numbers in the reason are masked so a moving price does not
    count as a new reason; a genuinely different reason still sends. A store failure sends (told twice
    beats told nothing)."""
    try:
        p = r.get("play") or {}
        k = (derive_key(p) or p.get("play_key") or "") + "|" + re.sub(r"[\d.,$+-]+", "#", str(reason))[:120]
        tok = "xrfs" + hashlib.sha1(k.encode()).hexdigest()[:12]
        if registry.enabled() and registry.claim_token(tok):
            registry.mark_handled([tok], "reported")
            return True
        return not registry.enabled()
    except Exception:
        return True


def lane_note(r, head, res=None, book=None, limit=None, extra=""):
    """ONE notification body for every lane and every order state, so no lane can drift into
    reporting less than another (Peter, Nov 11). Carries lane, state, game, bet and line, the
    execution odds AFTER FEES, the exchange, the stake, the fill status and the order id."""
    p, lv, res = r.get("play") or {}, (r.get("live") or {}), (res or {})
    bk = book or res.get("book") or lv.get("book") or "?"
    shown = res.get("avg_price") if res.get("avg_price") is not None else (
        limit if limit is not None else lv.get("am"))
    asked = res.get("asked_stake") if res.get("asked_stake") is not None else lv.get("risk")
    fs, oid = res.get("filled_stake"), res.get("order_id")
    out = [f"{lane_tag(r)}{head}", f"{p.get('sport') or ''} {p.get('game') or ''}".strip()]
    if p.get("source") == "bm1":             # Dec 7 (Peter): every BM1 alert shows the heading and the four lines
        out[0] = BM1_HEAD["filled" if head == "FILLED" else "none" if ("REFUSED" in head or head == "NO FILL")
                          else "working"] + f" ({lane_tag(r).strip()} {head})"
        _st = (f"BOT FILLED - {BOOK_NAME.get(bk, bk)}" if head == "FILLED" else f"{head} - {BOOK_NAME.get(bk, bk)}")
        out[1:1] = bm1_block(p, r, _st + (f" at {int(shown):+d} after fees" if shown is not None else "")
                             + (f" ({bm1_tier(_am_dec(shown), p)})" if shown is not None and bm1_tier(_am_dec(shown), p) else ""))
    out.append(p.get("bet") or "")          # the alert, as Peter saw it
    took = bet_text(r, lv.get("line"), shown) if shown is not None else ""
    if took and "?" not in took:             # the line actually taken, when it differs
        out.append(f"took: {took}")
    elif lv.get("line") is not None and shown is not None:
        out.append(f"took: {fmt_line((r.get('reval') or {}).get('mtype'), lv['line'])} at {int(shown):+d}")
    out.append(f"{BOOK_NAME.get(bk, bk)}" + (f" at {int(shown):+d} after fees" if shown is not None else ""))
    if asked:
        out.append(f"stake ${float(asked):,.2f}"
                   + (f" to win ${float(lv['to_win']):,.2f}" if lv.get("to_win") else ""))
    if "REFUSED" in head:
        out.append("NOTHING PLACED - no order was sent. The play stays eligible and is retried next run while the price is there.")
    elif fs is None:
        out.append("fill: UNKNOWN - counted in full until a read confirms it")
    elif float(fs) <= 0:
        out.append("fill: NONE")
    elif asked and float(fs) < float(asked) - 0.01:
        out.append(f"fill: PARTIAL ${float(fs):,.2f} of ${float(asked):,.2f}")
    else:
        out.append(f"fill: FULL ${float(fs):,.2f}")
    out.append(f"order {oid}" if oid else "order id: none")
    if extra:
        out.append(extra)
    # Nov 19 (Peter, item 2): the SAME play id on every message of a play's life, so TRIGGER,
    # ORDER, FILL and GRADE can be read as one thread. pid() already exists and is already the
    # dedupe token, so this adds an identifier rather than inventing one. A play with no key gets
    # "ID: unavailable" - never a fabricated id.
    out.append(f"ID: {play_id(p)}")
    return "\n".join(x for x in out if x)


def live_stake(am, unit=None):
    """(risk, to_win) for one unit, per PETER'S RULE, Nov 10: "If + money we bet 300. That's the rule."

    Minus money sizes to WIN the unit: -110 risks $330 to win $300.
    Plus money RISKS the unit: +150 risks $300 to win $450.

    This asymmetry is DELIBERATE and is not to be "corrected". I changed it on Nov 10 after a
    review called the unit inconsistent - the mechanics I described were right (plus money does
    risk $300 rather than win $300) but the intent was not mine to infer, and Peter's rule is the
    rule. Reverted within minutes; no order was placed in the window. The lesson is that verifying
    a finding's arithmetic is not the same as verifying that the behaviour is unintended, and a
    live-money default is exactly where that distinction matters.

    ProphetX takes 2% of winnings (liquidity_monitor.PX_FEE), so the minus-money $300 nets about
    $294 there. Left as gross, per the same rule.

    `unit` overrides the lane's stake and defaults to LIVE_UNIT, so Lane 1 call sites are unchanged.
    The board pilot passes BOARD_UNIT ($200 to win).
    """
    u = float(unit if unit else LIVE_UNIT)
    risk = u if am > 0 else u * abs(am) / 100
    return round(risk, 2), round(u * am / 100 if am > 0 else u, 2)


WATCH_MIN = 10   # Oct 27 (Muse): a phase-1-qualifying alert with no Muse verdict 10 min after the executor saw it -> push


def _first_email_time(M, token):
    """Internal date (UTC) of the earliest email carrying this token, or None."""
    uids = gsearch_strict(M, token)
    best = None
    for uid in uids[:5]:
        typ, data = M.uid("FETCH", uid, "(INTERNALDATE)")
        if typ == "OK" and data and data[0]:
            m = re.search(rb'INTERNALDATE "([^"]+)"', data[0] if isinstance(data[0], bytes) else data[0][0])
            if m:
                t = datetime.fromtimestamp(time.mktime(imaplib.Internaldate2tuple(b'INTERNALDATE "' + m.group(1) + b'"')), timezone.utc)
                best = t if best is None or t < best else best
    return best


def muse_watchdog(now, muse_plays, rplays, feed):
    """Every run: phase-1-qualifying SENT alerts (coded view, ignoring Muse AGREE) whose executor decision is 10+ min old
    with NO Muse verdict on the same game+market+side -> one phone push per play ('No Muse verdict'), recorded by a
    token in a short email so it never repeats. 2:00-5:00 AM ET is Muse's pause: those alerts get their 10 min from
    5:00 AM, and no push is sent inside the pause. Counts only in the public log."""
    et = now.astimezone(lm.ET)
    if 2 <= et.hour < 5:
        return 0
    have = set(MUSE_DISAGREE)   # a deliberate DISAGREE is a verdict, not a missing one
    for p in muse_plays:
        have |= {p.get("play_key"), derive_key(p)}
    late = []
    try:
        M = imap_open()
        try:
            for p in rplays:
                k = derive_key(p)
                if not k or k in have:
                    continue
                ent = feed_entry(p, feed)
                if not ent or not agree_rules.phase1(ent, True)[0]:
                    continue
                tok = "xwdog" + hashlib.sha1(k.encode()).hexdigest()[:12]
                if gsearch_strict(M, tok):
                    continue   # already pushed once
                seen = _first_email_time(M, pid(p["play_key"]))   # the executor's decision email for this play
                if seen is None:
                    continue   # not decided yet (this run decides it); the clock starts then
                start = seen
                st_et = seen.astimezone(lm.ET)
                if 2 <= st_et.hour < 5:   # decided inside the pause: the clock starts at 5:00 AM ET
                    start = st_et.replace(hour=5, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
                if now - start >= timedelta(minutes=WATCH_MIN):
                    late.append((p, ent, tok, round((now - start).total_seconds() / 60)))
        finally:
            imap_close(M)
    except Exception as ex:
        print(f"watchdog check failed: {str(ex)[:60]}")
        return 0
    for p, ent, tok, mins in late:
        head = f"{p.get('sport')} {p.get('game')} | {p.get('bet')}\nQualifies for LIVE, no Muse verdict after {mins} min. "
        # THE TEXT HAS TO MATCH THE GATE, and for ten days it did not. Since Oct 30 Muse is a VETO:
        # RULES_LIVE defaults on, so a missing verdict blocks nothing and only a DISAGREE stops a
        # play. The phone push below was correctly silenced then, but this message still said "Live
        # won't bet it without Muse AGREE. Ping Muse." and the EMAIL sent it unconditionally. On
        # Nov 9 I read that line in the watchdog mail and told Peter the reason there were no plays
        # was Muse's silence. It was not - Lane 1 is totals-unders-only and the day's candidates
        # were overs and spreads. A stale sentence in an alert cost a wrong answer, so the text now
        # follows RULES_LIVE instead of restating a gate that is off.
        msg = head + ("This blocks nothing - Muse is a veto, so only a DISAGREE stops a play. "
                      "Note only, no action needed." if RULES_LIVE else
                      "Live won't bet it without Muse AGREE. Ping Muse.")
        if not RULES_LIVE:   # Oct 30: with coded-AGREE live, a missing Muse verdict blocks nothing -> no phone message
            # Peter, Nov 22: "I want only live bet alerts... alert the play and what happens to
            # it." A missing Muse verdict is a watchdog on an AGENT, not an outcome for a play -
            # the play's own REFUSED / NO FILL / FILLED message still reports what happened to it.
            # ntfy and the watchdog email are unchanged; only the Telegram leg is gone.
            push("No Muse verdict: " + (p.get("bet") or "")[:50], msg, mirror=False)
        try:
            send(f"Bets watchdog: no Muse verdict ({(p.get('bet') or '')[:40]})", msg + f"\n\n{tok}")
        except Exception:
            pass
    print(f"Watchdog: {len(late)} qualifying play(s) with no Muse verdict after {WATCH_MIN} min")   # counts only
    return len(late)


def held_tok(key):
    """Token on HELD entries (positions unreadable): the play is NOT marked handled, so the next run retries it;
    this token only stops the phone alert from repeating every 10 minutes."""
    return "xheld" + hashlib.sha1(key.encode()).hexdigest()[:12]


NOTIFY = collections.Counter()   # (channel, outcome) -> count for THIS run; printed in the public log, counts only


def push(title, body, mirror=True):
    """Phone alert through the same ntfy topic as the sharp alerts (no amounts)."""
    topic = os.environ.get("NTFY_TOPIC", "")
    if not topic:
        NOTIFY[("ntfy", "NOT CONFIGURED")] += 1
        LOG.append("NTFY NOT CONFIGURED: no topic - no ntfy alert was sent")
        return False   # no topic configured: nothing was delivered
    try:
        req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=body.encode(), method="POST",
                                     headers={"Title": title.encode("ascii", "ignore").decode(), "Priority": "high",
                                              "Tags": "warning"})
        _resp = urllib.request.urlopen(req, timeout=15)
        _resp.read()
        ok = 200 <= int(getattr(_resp, "status", 200) or 200) < 300   # ntfy answers 200 with the stored message
        NOTIFY[("ntfy", "delivered" if ok else "HTTP not ok")] += 1
    except Exception as ex:
        ok = False
        NOTIFY[("ntfy", "FAILED")] += 1
        LOG.append(f"NTFY SEND FAILED: {type(ex).__name__}")
        print(f"push failed: {str(ex)[:60]}")
    if mirror:   # Oct 27 (Peter): every ntfy push also lands in Telegram; mirror=False where a tg() line already says it
        tg(f"{title}\n{body}")
    # Nov 12 (Peter, "delivered, not merely that the push function was called"): report whether ntfy actually took
    # it. Purely additive - this function returned None before and every existing caller ignores the result, so no
    # caller's behaviour changes; it simply becomes possible to tell a delivered alert from a swallowed failure.
    return ok


def push_manual(title, body):
    """Dec 14 (Peter: "Make sure I get the alerts fast" / "Let's do the telegram" / "Manual alert chat"): every Hard
    Rock MANUAL PLAY also goes to a SEPARATE Telegram chat, TELEGRAM_MANUAL_CHAT_ID (same bot token). Nothing else is
    ever sent there, so that chat rings only when he must place a bet. Not configured -> counted, nothing sent.
    Never raises; returns True only when Telegram confirmed delivery."""
    chat = (os.environ.get("TELEGRAM_MANUAL_CHAT_ID") or "").strip()
    if not chat:   # linked once by manual-chat-setup into the private registry
        try:
            import registry
            _d, _ = registry.read_json("health/manual_chat.json")
            chat = str((_d or {}).get("chat_id") or "").strip()
        except Exception:
            chat = ""
    if not chat:
        NOTIFY[("telegram-manual", "NOT CONFIGURED")] += 1
        LOG.append("MANUAL ALERT CHAT NOT CONFIGURED: TELEGRAM_MANUAL_CHAT_ID unset - main chat only")
        return False
    ok = tg(f"{title}\n{body}", chat=chat)
    NOTIFY[("telegram-manual", "delivered" if ok else "FAILED")] += 1
    return ok


def tg(text, chat=None):
    """Message to Peter's Telegram. Returns True ONLY on a delivery Telegram itself confirmed.

    Nov 13 (Peter): "Telegram API success is verified before marking a notification delivered" and
    "missing Telegram credentials generate an observable health failure". Three defects, all here:

      1. It returned None unconditionally, so no caller could tell delivered from lost - and
         novig_reports promoted its claim straight after calling this, marking a report complete
         without knowing anything had arrived.
      2. It NEVER INSPECTED `ok`. Telegram answers HTTP 200 with {"ok": false, "description": ...}
         for "chat not found" and "bot was blocked by the user", so a permanently silent bot read
         as success on every pass. The repo's own telegram-test workflow checks r.get("ok"); the
         production path did not.
      3. Missing credentials returned silently and a failure only reached stdout, so neither was
         visible in the run LOG that every run now prints.

    Still never raises: a notification must not break an order path. The VERDICT is the product."""
    tok, chat = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip(), (chat or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not tok or not chat:
        NOTIFY[("telegram", "NOT CONFIGURED")] += 1
        LOG.append("TELEGRAM NOT CONFIGURED: no bot token or chat id - no Telegram alert was sent")
        print("telegram NOT CONFIGURED (missing token or chat id)", flush=True)
        return False
    # Nov 22 (Peter): colour symbol + bold header on EVERY message. Formatting only. The decorated
    # HTML goes first and the undecorated-but-symbolled plain text is the fallback, because
    # Telegram answers ok:false for malformed HTML and a stray '<' must never cost an alert.
    import paid_data
    if paid_data.telegram_off():   # Dec 21 (Peter: "turn all telegram off") - logged, not sent
        print("TELEGRAM OFF: message not sent")
        return False
    import tg_format
    html, plain = tg_format.decorate(text)
    for payload in ({"chat_id": chat, "text": html[:3500], "parse_mode": "HTML"},
                    {"chat_id": chat, "text": plain[:3500]}):
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
                                         data=json.dumps(payload).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            body = urllib.request.urlopen(req, timeout=15).read().decode()
            if bool((json.loads(body) or {}).get("ok")):
                NOTIFY[("telegram", "delivered")] += 1
                return True
            # 200 with ok:false - the silent-failure case. Counts only in the public log; the
            # description can name the chat, so it goes no further than a short reason.
            LOG.append(f"TELEGRAM REFUSED the message: {str((json.loads(body) or {}).get('description'))[:60]}")
            print("telegram send refused (ok:false)", flush=True)
        except Exception as ex:
            LOG.append(f"TELEGRAM SEND FAILED: {str(ex)[:60]}")
            print("telegram send failed", flush=True)
    NOTIFY[("telegram", "FAILED")] += 1
    return False


def tg_push(title, text):
    """One message, IDENTICAL text, on Telegram and ntfy, so neither channel can be the one that
    missed an outcome. Each channel is attempted independently - ntfy still fires when Telegram is
    down, which is the point of having two.

    Returns (telegram_ok, ntfy_ok) so a caller that must know whether anything arrived can ask.
    Nov 13 (Peter): the verdict used to be unavailable, so "delivered" was an assumption."""
    t = tg(text)
    n = False
    try:
        n = bool(push(title, text, mirror=False))
    except Exception as ex:
        LOG.append(f"ntfy copy failed: {str(ex)[:50]}")
    return t, n


def wp(key):
    """Token written ONLY on WOULD PLACE / PLACED entries, so the opposite side can find a side already taken."""
    return "xwp" + hashlib.sha1(key.encode()).hexdigest()[:12]


def retry_tok(key):
    """Token on a play whose order was REFUSED with nothing placed (Peter, Nov 11: "retry").

    Deliberately NOT an xpid: already_handled() must keep answering "not handled" so the next run
    re-evaluates the play from scratch. Its only job is to stop the LIVE PLAY phone alert repeating
    on every retry - the same division of labour as held_tok(). Nine candidates were permanently
    skipped on Nov 11 because a refusal wrote a real xpid, which read as a completed decision."""
    return "xrty" + hashlib.sha1(key.encode()).hexdigest()[:12]


def order_retryable(r):
    """True only when this run placed NOTHING for this play and the refusal can change by next run.

    Defaults to NOT retryable in every uncertain case, because the two mistakes are not symmetric:
    wrongly retrying a PLACED order risks a double bet, while wrongly not retrying a refused one
    costs an opportunity. So this demands positive proof that nothing went out - a refused status,
    no order id, no resting bid, and no placed remainder on any other venue. A "dry" status (live
    switch off) is NOT retryable either: nothing is ever placed in that mode, so retrying would
    re-alert the same play every run forever."""
    lv = (r.get("live") or {})
    o = lv.get("order") or {}
    if r.get("verdict") != "WOULD PLACE" or o.get("status") != "refused":
        return False
    if o.get("order_id") or o.get("filled_stake"):
        return False                                   # something exists at a venue - never retry
    if (lv.get("rest") or {}).get("status") == "placed":
        return False
    return not any((m or {}).get("status") == "placed" for m in (lv.get("more") or []))


def opposite_key(p):
    k = derive_key(p)
    if not k:
        return None
    sport, game, kind, side = k.split("|", 3)
    if kind == "total":
        return f"{sport}|{game}|total|{'UNDER' if side == 'OVER' else 'OVER'}"
    teams = lm.split_teams(game) or ()
    other = [t for t in teams if t != side]
    return f"{sport}|{game}|side|{other[0]}" if other else None


def handled_keys(p):
    """The pid namespace(s) this play is deduped under - the ONLY place that rule lives.

    source rules/lane2 get their own namespace, so Muse's verdict on the same play is still
    evaluated (Lane 2 too: it never blocks or is blocked by another lane's record)."""
    if p.get("source") == "bm1" and p.get("bm1_round"):
        return {f"{p['play_key']}#r{int(p['bm1_round'])}"}   # Dec 6: each re-post round is its own decision
    if p.get("source") in ("rules", "lane2", "bm1"):
        # Dec 6 (Peter: "I didn't get a telegram"): BM1 too. Its Packers/Saints Over 44.5 hand-off was never
        # priced because Lane 1 had alerted the same game+side at 8:37, so the game+side token read it as handled.
        # The exposure guards still stop a double bet - LIVEKEYS (an order or resting bid any lane sent), the
        # Novig/Kalshi/ProphetX/PM positions and Peter's holds and tracker - this only stops a SKIP being inherited.
        return {p["play_key"]}
    return {p["play_key"], derive_key(p) or p["play_key"]}


LEDGER_ROWS = []   # Nov 11: the ledger rows bot_orders() parsed THIS RUN, from whichever store it
# read. kalshi_rest_reports() reuses them instead of running a second full "Bets LIVE:" scan with
# its own RFC822 fetches - the same work, done twice, measured at 68.6s. Empty means bot_orders()
# has not run or could not read, and the reporter then falls back to its own scan.
TOKRE = re.compile(r"\b(?:xpid|xrty|xwp)[0-9a-f]{12}\b")
TOKENS_SEEN = set()   # Nov 11: every dedupe/side token found while bot_orders already had the
# "Bets LIVE:" emails open. Collected there so the token backfill costs NO extra Gmail scan.
SEEN = {"tok": {}}   # this run's token map from handled_pids(): xpid -> handled, xrty -> already alerted
HANDLED_DAYS = 4   # Nov 11 (Peter, "why are you looking back so far"): the dedupe search had NO date
# bound at all - X-GM-RAW "xpid..." scanned the whole mailbox history, for every pid, every run, which
# is why one search cost ~30s. Bounded to the same 4-day window bot_orders() already uses for the
# order registry, so the two stores cover the same period and a play cannot be "forgotten" by one
# while the other still counts its money. Games here start within hours of the alert, so a pid older
# than four days cannot belong to a live play.


def handled_pids(M, cands, chunk=20, days=HANDLED_DAYS):
    """{pid: True/False} for every candidate's pids, in ONE Gmail search instead of two per play.

    Nov 11 (Peter, "we need to get rid of checking emails"): already_handled() ran up to two
    X-GM-RAW searches per candidate. Measured on run 43052291191: 9 candidates, 15:50:46 -> 15:55:16
    = 4.5 minutes of serial Gmail round-trips to conclude "new: 0" - about 30s per candidate, and
    the single largest cost in the run, larger than the 79s registry read.

    Gmail's raw search takes OR, and a message matching `a OR b` is a superset of the messages any
    single-term search would return. So: one OR search per chunk finds the few run emails carrying
    ANY of the pids, those messages are fetched once, and each pid is then checked against that text
    in memory. Per-pid answers are identical; the round trips go from 2N to roughly 1.

    FAILS CLOSED exactly as gsearch_strict does. Nov 8's rule still governs: this is the
    duplicate-bet guard, and a guard that answers "no" when it cannot see is fail-open on money, so
    every failure raises and aborts the run rather than reporting "never placed before". Run
    42351892592 (7 Nov) proved the search layer really does drop mid-call (SSLEOFError inside this
    very function), which is why nothing here is wrapped in a forgiving try."""
    # Both token families in the SAME search: xpid answers "handled, never touch again" and xrty
    # answers "refused before, retry but do not re-alert". Asking for them together costs nothing
    # extra - same round trips, same fetched messages.
    want = sorted({pid(k) for p in cands for k in handled_keys(p)}
                  | {retry_tok(k) for p in cands for k in handled_keys(p)})
    if not want:
        return {}
    # Nov 11 (Peter): the private registry answers this when it is known complete AND the claim is
    # fresh - no Gmail at all. Measured 13.6s on Gmail for 21 candidates against ~0.3s for one
    # contents GET. Until the token backfill has run, or if the store cannot be read, Gmail is used
    # exactly as before: a store that might be missing a token must never answer "not handled",
    # because that is how a play gets processed - or bet - twice.
    if registry.enabled():
        try:
            if registry.tokens_complete():
                have = registry.token_set()
                LOG.append(f"dedupe answered by the private store ({len(want)} tokens, no Gmail)")
                return {x: (x in have) for x in want}
            LOG.append("dedupe fell back to Gmail: completeness claim missing or stale")
        except Exception as ex:
            LOG.append(f"token store unreadable, using Gmail: {str(ex)[:50]}")
    # Nov 23 (Peter): a DOGS candidate's tokens are never put into a Gmail search. On this fallback path they are
    # answered "handled" instead, so the play is left out of THIS run (nothing is recorded, so the next run with a
    # complete store sees it again). A token another lane also asks for is still searched for that lane.
    _all = want
    _keep = {t for p in cands if not dogs_strict(p) for k in handled_keys(p) for t in (pid(k), retry_tok(k))}
    _dogs_only = set(_all) - _keep
    if _dogs_only:
        LOG.append(f"DOGS: {len(_dogs_only)} token(s) withheld from the Gmail fallback - those plays sit this run out")
    want = sorted(_keep)
    uids, seen = [], set()
    for i in range(0, len(want), chunk):
        q = f"newer_than:{days}d (" + " OR ".join(want[i:i + chunk]) + ")"
        typ, data = M.uid("SEARCH", "X-GM-RAW", '"' + q + '"')
        if typ != "OK":
            raise RuntimeError("Gmail search failed")   # same contract as gsearch_strict
        for u in (data[0].split() if data and data[0] else []):
            if u not in seen:
                seen.add(u)
                uids.append(u)
    blob = []
    for u in uids:
        typ, d = M.uid("FETCH", u, "(RFC822)")   # RFC822: the same surface X-GM-RAW searched
        if typ != "OK" or not d or not d[0]:
            raise RuntimeError("Gmail fetch failed")
        raw = d[0][1] if isinstance(d[0], tuple) and len(d[0]) > 1 else b""
        blob.append(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw))
    text = "\n".join(blob)
    return dict({x: (x in text) for x in want}, **{x: True for x in _dogs_only})


def already_handled(M, p, seen=None):
    """Handled before under its own key OR under the play's game+side key (so a re-sent play never runs twice).

    `seen` is the handled_pids() map for this run. Passed, this is a dict lookup and touches no
    network; omitted, it falls back to the original per-pid strict searches so every existing caller
    and test keeps working unchanged."""
    keys = handled_keys(p)
    if seen is not None:
        return any(seen.get(pid(k), False) for k in keys)
    # same date bound as the batched path, so the two agree and neither scans the whole mailbox
    return any(gsearch_strict(M, f"newer_than:{HANDLED_DAYS}d {pid(k)}") for k in keys)


# ---------------------------------------------------------------- Polymarket US (public gateway, no key)
_PMUS = {}


def pmus_events(sport):
    if sport not in _PMUS:
        evs = []
        for slug in PMUS_LEAGUES.get(sport, []):
            try:
                d = lm.get(f"{PMUS}/v2/leagues/{slug}/events", {"limit": 200})
                evs = d.get("events") or []
                if evs:
                    break
            except Exception:
                continue
        _PMUS[sport] = evs
    return _PMUS[sport]


def pmus_type(mk):
    """FULL-GAME markets only: never halves, quarters, periods, innings or team totals."""
    smt = (mk.get("sportsMarketType") or mk.get("sportsMarketTypeV2") or mk.get("marketType") or "").lower()
    if "full_game" not in smt or any(w in smt for w in ("half", "quarter", "period", "inning", "team_total", "player",
                                                         "team_points")):   # Nov 4: team points totals (slug "-tt-")
        return None
    if "-tt-" in (mk.get("slug") or ""):
        return None
    if any(w in smt for w in ("spread", "handicap", "run_line", "puck_line")):
        return "spread"
    if "total" in smt or "over_under" in smt:
        return "total"
    if "winner" in smt or "money" in smt:
        return "moneyline"
    return None


def pmus_side_team(s, ev, teams, sport):
    """Which game team a market side is: by teamId against the event's teams, else by its description."""
    tid = s.get("teamId") or s.get("participantId")
    if tid is not None:
        for t in ev.get("teams") or []:
            if str(t.get("id")) == str(tid) or str(t.get("participantId")) == str(tid):
                return lm.team_side(t.get("name") or "", list(teams), sport)
    return lm.team_side(s.get("description") or s.get("identifier") or "", list(teams), sport)


def pmus_game_markets(ev, markets):
    """All markets of one game (cached per run): by gameId, else the event's own page."""
    ck = ("game", ev.get("slug") or ev.get("id") or id(ev))
    if ck not in _PMUS:
        _PMUS[ck] = _pmus_game_markets(ev, markets)
    return _PMUS[ck]


def _pmus_game_markets(ev, markets):
    gid = next((m.get("gameId") for m in markets if m.get("gameId")), None) or ev.get("gameId")
    tries = []
    if gid:
        tries.append(("gameId", f"{PMUS}/v1/markets", {"gameId": gid, "limit": 100}))
    if ev.get("slug"):
        tries.append(("event slug", f"{PMUS}/v1/events/slug/{ev['slug']}", None))
        tries.append(("events?slug", f"{PMUS}/v1/events", {"slug": ev["slug"]}))
    if ev.get("id"):
        tries.append(("events?id", f"{PMUS}/v1/events", {"id": ev["id"]}))
    for how, url, params in tries:
        try:
            d = lm.get(url, params)
        except Exception as ex:
            _PMUS["how"] = f"{how}: {str(ex)[:40]}"
            continue
        mks = d.get("markets") if isinstance(d, dict) else d
        if isinstance(d, dict) and not mks:
            mks = (d.get("event") or {}).get("markets")
        if isinstance(d, dict) and not mks and d.get("events"):
            mks = [m for e in d["events"] for m in (e.get("markets") or [])]
        if mks:
            _PMUS["how"] = f"{how}: {len(mks)} markets"
            return [m for m in mks if isinstance(m, dict)]
        _PMUS["how"] = f"{how}: none"
    return []


def pmus_check(al, mtype, side, line, price, teams):
    st = datetime.fromisoformat(al["start_utc"].replace("Z", "+00:00"))
    arow = {"league": al["sport"], "date": st.astimezone(lm.ET).date().isoformat(), "teams": list(teams)}
    for ev in pmus_events(al["sport"]):
        names = [t.get("name") for t in (ev.get("teams") or []) if t.get("name")]
        et = tuple(names[:2]) if len(names) >= 2 else lm.split_teams(ev.get("title") or "")
        when = ev.get("startTime") or ev.get("startDate") or ev.get("eventDate")
        try:
            d = datetime.fromisoformat(str(when).replace("Z", "+00:00")).astimezone(lm.ET).date().isoformat()
        except Exception:
            d = arow["date"]
        if not et or not lm.same_game(arow, {"league": al["sport"], "date": d, "teams": list(et)}):
            continue
        cands = []
        markets = list(ev.get("markets") or [])
        if mtype != "moneyline":   # league listing carries the winner market only: fetch this game's other markets
            markets += pmus_game_markets(ev, markets)
        for mk in markets:
            mt = pmus_type(mk)
            if mt != mtype or not mk.get("slug"):
                continue
            for s in mk.get("marketSides") or []:
                desc = (s.get("description") or s.get("identifier") or "")
                if mtype == "total":
                    ok = ("over" in desc.lower() and side == "OVER") or ("under" in desc.lower() and side == "UNDER")
                else:
                    ok = pmus_side_team(s, ev, teams, al["sport"]) == side
                if ok:
                    ln = lm.num(mk.get("line"))
                    if mtype == "spread":   # the side's own signed line is in its label, e.g. "+12.50" / "-12.50"
                        sl = lm.signed_num(desc)
                        sline = sl if sl is not None else (ln if s.get("long") is not False else (-ln if ln is not None else None))
                    else:
                        sline = ln
                    cands.append((mk, bool(s.get("long", True)), sline))
        if not cands:
            seen, types = [], set()
            for mk in markets:   # one example per team-level market type (skip player props)
                t = str(mk.get("sportsMarketType") or mk.get("marketType"))
                if "player" in t.lower() or t in types:
                    continue
                types.add(t)
                seen.append(f"{t} line={mk.get('line')} sides="
                            + "/".join(f"{s.get('description') or s.get('identifier')}({'L' if s.get('long') else 'S'})"
                                       for s in mk.get("marketSides") or []))
            seen = seen[:12]
            seen.append(f"fetch: {_PMUS.get('how', '-')}")
            return {"status": "market_not_on_polymarket_us", "seen": seen}
        mk, is_long, pline = (cands[0] if line is None else
                              min(cands, key=lambda c: abs((c[2] if c[2] is not None else 1e9) - line)))
        book = (lm.get(f"{PMUS}/v1/markets/{mk['slug']}/book") or {}).get("marketData") or {}
        def px(x):
            v = x.get("px")
            return lm.num(v.get("value") if isinstance(v, dict) else v)
        if is_long:   # buy YES = take offers
            levels = [(px(o), px(o) * lm.num(o.get("qty"))) for o in book.get("offers") or [] if px(o) is not None]
        else:         # buy NO = sell YES into bids: cost 1 - bid
            levels = [(round(1 - px(b), 4), (1 - px(b)) * lm.num(b.get("qty"))) for b in book.get("bids") or [] if px(b) is not None]
        # PMUS_FEE prices the economics; PMUS_QUAL_FEE freezes every eligibility gate at the old rate
        return bc.ladder_result(levels, price, line, pline, {"market_slug": mk["slug"], "long_side": is_long},
                                PMUS_FEE, PMUS_QUAL_FEE)
    return {"status": "game_not_on_polymarket_us",
            "seen": [ev.get("title") for ev in pmus_events(al["sport"])[:0]] or [f"{len(pmus_events(al['sport']))} {al['sport']} events listed"]}


# ---------------------------------------------------------------- Novig positions (read-only key) for dedupe/conflict
_NVERR = {"why": ""}


def novig_positions():
    try:
        import novig_signed as nv
        if not nv.ready():
            # Nov 12 (Peter: "Fix ... the Novig cloud-read failure. Preserve freshness checks on
            # the fallback snapshot."). This used to return None here and go BLIND without trying
            # the home runner's snapshot at all - the fallback below only runs when the cloud read
            # ATTEMPT raises. So a key that would not load blinded the bot even while a fresh
            # snapshot sat there, which is the POSITIONS UNREADABLE Peter saw at 11:29 while a
            # diagnostic read the same snapshot fine minutes later.
            #
            # Note on the cloud read itself: it is EXPECTED to fail. Novig blocks datacenter IPs
            # (HTTP 451), which is the whole reason the home runner exists. "cloud read failed" is
            # not a defect and must not be chased as one.
            #
            # FRESHNESS IS UNCHANGED: novig_snapshot() still enforces SNAP_MAX_MIN, still refreshes
            # once per run, and still returns None when the snapshot is stale or unreadable - so a
            # stale snapshot still blinds the bot and still blocks every live order. This only
            # stops a blind run when a FRESH snapshot can answer.
            _NVERR["why"] = "key not ready"
            snap = novig_snapshot()
            if snap is not None:
                return snap
            return None
        out = []
        # main wallet + the auto-place subaccount (the executor will bet from the subaccount)
        for kid in dict.fromkeys([nv._S["id"], (os.environ.get("NOVIG_TRADE_KEY_ID") or "").strip()]):
            if not kid:
                continue
            try:
                d = nv.get("/v3/portfolio/positions", {"keyId": kid})
            except Exception as ex:
                if kid == nv._S["id"]:
                    raise
                _NVERR["sub"] = str(ex)[:80]   # subaccount not readable with the read key: main wallet still checked
                continue
            for v in (d.values() if isinstance(d, dict) else [d]):
                out += v if isinstance(v, list) else (v.get("items") or [] if isinstance(v, dict) else [])
        _NVERR["src"] = "cloud read"
        return [p for p in out if int(p.get("qty") or 0) > 0]
    except Exception as ex:
        _NVERR["why"] = str(ex)[:120]
        snap = novig_snapshot()   # Oct 27: cloud read failed (often HTTP 451) -> the home runner's snapshot, if fresh
        if snap is not None:
            return snap
        return None


SNAP_URL = "https://api.github.com/repos/faros4life/novig-runner/contents/snapshot/novig_positions.json?ref=main"
SNAP_MAX_MIN = 15


def _snap_read(tok):
    req = urllib.request.Request(SNAP_URL, headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github.raw+json",
                                                    "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "sharp-monitor"})
    with urllib.request.urlopen(req, timeout=15) as r:
        snap = json.loads(r.read().decode())
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(snap["snapshot_utc"].replace("Z", "+00:00"))).total_seconds() / 60
    return snap, age


def _snap_refresh(_unused=None):
    """Oct 28: GitHub runs the home PC's 5-minute schedule late (gaps of an hour seen), so when the snapshot is stale the
    executor asks the home PC for a fresh one now (workflow_dispatch, which needs Actions write on novig-runner).

    Nov 28 (Peter, finishing the Nov 12 migration): this used to dispatch with the token the READS use, which is why
    every one of the 14 read-only workflows carrying NOVIG_SNAPSHOT_TOKEN could trigger a workflow on the runner repo.
    A dispatch is an authorization, so it now uses the dispatch credential and nothing else - the same rule
    book_live._dispatch_token() already enforces for orders, and the reason it has no fallback.

    Where that credential is absent - balances, signal-alerts, the board, every read-only job - there is simply no
    refresh, and the caller fails closed on a stale snapshot exactly as it did before. That costs nothing now:
    novig-positions is chained to novig-order-status as of today, so a fresh snapshot lands every ~5 minutes on its
    own, and this is the backup rather than the only trigger. Keeping the dispatch credential OUT of those jobs is
    the whole point of test_novig_authz's DISPATCH_ALLOWED list."""
    tok = book_live._dispatch_token()
    if not tok:
        return False
    for wf in ("novig-positions_1.yml", "novig-positions.yml"):
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/faros4life/novig-runner/actions/workflows/{wf}/dispatches",
                                         data=json.dumps({"ref": "main"}).encode(), method="POST", headers={
                                             "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                                             "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "sharp-monitor",
                                             "Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=15).read()
            return True
        except Exception:
            continue
    return False


def novig_snapshot():
    """Novig positions written by Peter's home runner (private repo novig-runner), read with a token scoped to that repo
    read with the narrow read credential (book_live._read_token: NOVIG_READ_TOKEN, falling back to the broad
    NOVIG_SNAPSHOT_TOKEN only while that migration finishes). Stale (>15 min) -> ask the home PC for a fresh one and
    wait up to ~90 s. Still stale, failed, or unreadable -> None (held)."""
    tok = book_live._read_token()
    if not tok:
        _NVERR["why"] += " | no snapshot token"
        return None
    # Nov 11 (Peter, "fail closed quickly"): the refresh wait runs ONCE PER RUN.
    #
    # Measured on run 43083072268: positions first attempt 80.0s, retry 239.4s, and Novig ended
    # blind anyway. novig_positions() is called twice per run - the parallel read and then the
    # parallel retry - and each call that found a stale snapshot asked the home PC for a fresh one
    # and slept up to 90s waiting. Waiting a second time cannot help: nothing between the two
    # attempts makes a home PC that did not answer in 90 seconds answer in the next 90.
    #
    # Fails closed exactly as before - a stale snapshot still returns None, Novig is still blind,
    # and no live order goes out on any venue. It just reaches that answer in seconds.
    if _NVERR.get("waited"):
        _NVERR["why"] += " | snapshot still stale (refresh already awaited this run)"
        return None
    try:
        snap, age = _snap_read(tok)
        if (age > SNAP_MAX_MIN or not snap.get("ok")) and _snap_refresh(tok):
            _NVERR["waited"] = True   # one refresh wait per run, however many callers ask
            for _ in range(9):
                time.sleep(10)
                try:
                    s2, a2 = _snap_read(tok)
                except Exception:
                    continue
                if a2 < age:
                    snap, age = s2, a2
                    break
        if not snap.get("ok"):
            _NVERR["why"] += f" | home snapshot failed ({str(snap.get('error'))[:60]})"
            return None
        if age > SNAP_MAX_MIN:
            _NVERR["why"] += f" | home snapshot {age:.0f} min old (max {SNAP_MAX_MIN})"
            return None
        _NVERR["src"] = f"home snapshot, {age:.0f} min old (cloud read failed)"
        return [p for p in snap.get("positions") or [] if int(p.get("qty") or 0) > 0]
    except Exception as ex:
        _NVERR["why"] += f" | home snapshot unreadable ({str(ex)[:60]})"
        return None


def novig_side_of(m, p, teams, sport):
    """The SIDE a Novig position is on, identified by outcomeId against the market definition: "OVER"/"UNDER", a team
    index, or None when it cannot be read. Nov 12: the outcome NAME is only a label - an empty or unexpected one used
    to be read as UNDER for totals and skipped entirely for spreads, and both of those answer "no duplicate" about a
    position the guard could not actually read."""
    outs = m.get("outcomes") or []
    o = next((x for x in outs if x.get("outcomeId") == p.get("outcomeId")), None)
    if o is None:
        return None                     # the position's outcome is not in this market definition
    name = (o.get("name") or "").strip().lower()
    pt = bc.N_MKT.get((m.get("marketType") or "").upper())
    if pt == "total":
        if "over" in name:
            return "OVER"
        if "under" in name:
            return "UNDER"
        # no name to read: fall back to the ORDER of the two outcomes, which Novig lists over-then-under, and only
        # when there are exactly two and BOTH are unnamed - otherwise say nothing.
        if len(outs) == 2 and not any((x.get("name") or "").strip() for x in outs):
            return "OVER" if outs.index(o) == 0 else "UNDER"
        return None
    if pt in ("moneyline", "spread"):
        return lm.team_side(name, list(teams), sport)
    return None


def novig_conflict(al, mtype, side, teams, nres, pos, mks_by_event):
    """'duplicate' / 'conflict' / ('unknown', why) / None from Peter's open Novig positions on this game. Spread and
    moneyline on the same team count as the same play; opposite team = conflict. Totals only against totals.

    Nov 12 (Peter): FAILS CLOSED. A position on a comparable market whose side cannot be read returns ('unknown', why)
    and the caller holds the play - previously such a position was skipped (spreads) or guessed as UNDER (totals), so a
    real duplicate could pass straight through."""
    if not pos or nres.get("status") != "ok":
        return None
    mid = nres.get("market_id")
    ev = next((e for e, mks in mks_by_event.items() if any(m["marketId"] == mid for m in mks)), None)
    if not ev:
        return None
    by_id = {m["marketId"]: m for m in mks_by_event[ev]}
    unknown = None
    for p in pos:
        m = by_id.get(p.get("marketId"))
        if not m:
            continue
        pt = bc.N_MKT.get((m.get("marketType") or "").upper())
        if not ((mtype == "total" and pt == "total") or (mtype in ("moneyline", "spread") and pt in ("moneyline", "spread"))):
            continue
        ps = novig_side_of(m, p, teams, al["sport"])
        if ps is None:
            unknown = f"a Novig position on this game ({p.get('marketId')}/{p.get('outcomeId')}) has no readable side"
            continue
        return "duplicate" if ps == side else "conflict"
    return ("unknown", unknown) if unknown else None


# ---------------------------------------------------------------- one play
def book_line(r):
    for k in ("line", "novig_line", "prophetx_line"):
        if r.get(k) is not None:
            return lm.num(r.get(k))
    return None


def line_ok(mtype, side, alert_line, bl):
    """The book's line is the alert line or BETTER for this side (spread: more points; over: lower; under: higher)."""
    if mtype == "moneyline":
        return True
    if alert_line is None or bl is None:
        return False
    if mtype == "spread":
        return bl >= alert_line - 1e-9
    return bl <= alert_line + 1e-9 if side == "OVER" else bl >= alert_line - 1e-9


def american_to_prob(a):
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


# Novig submissions are paused in book_live.novig_place (repo variable EXEC_NOVIG_SUBMIT, default off) - the ONE
# chokepoint covering BOTH the live order and the resting bid. Nothing here adds a second switch: two switches with
# two names is how a venue ends up believed-paused while one path still submits.


LIVE_BOOKS = tuple(b.strip() for b in (os.environ.get("EXEC_LIVE_BOOKS") or "prophetx,kalshi,polymarket_us,novig").split(",")
                   if b.strip())   # Oct 28 (Peter): books the bot may fill phase-1 plays on; repo VARIABLE EXEC_LIVE_BOOKS
PX_TOL_CENTS = 2   # Peter, Oct 27: ProphetX (the live book) may fill up to 2 cents worse than the alert's after-fee price
# Peter, Nov 11: Novig gets the SAME 2-cent allowance as ProphetX, on BOTH lanes (phase 1 and board v3).
# Kalshi and Polymarket US keep zero tolerance - their fee-adjusted pricing rules are unchanged.
# Eligibility only: the allowance widens the gate and the depth threshold, never the ranking key (c_eq).
TOL_BOOKS = tuple(x.strip() for x in (os.environ.get("EXEC_TOL_BOOKS", "") or "prophetx,novig").split(",") if x.strip())

# Peter, Nov 6: on an EXACT net-price tie, a fixed documented venue order, applied identically in
# selection and in reporting, so the choice is deliberate and reproducible rather than whatever
# order a dict happened to iterate in.
VENUE_ORDER = ("novig", "prophetx", "kalshi", "polymarket_us")


TRIGGER_BOOK = {"kalshi": "kalshi", "novig": "novig", "novig.us": "novig", "prophetx": "prophetx",
                "polymarket_us": "polymarket_us", "polymarket.us": "polymarket_us", "polymarket us": "polymarket_us"}


def trigger_first(r, ent):
    """Nov 17 (Peter, all live lanes): the venue that TRIGGERED the alert gets the order first, at the alert price or
    better (its price already includes fees); any unfilled balance goes to Novig next, then the remaining live venues
    in their usual best-price order. If the triggering venue no longer offers the alert price or better it is not in
    the list, so Novig goes first. Only venues already accepted at the alert number (or the approved tolerance) are
    ever reordered - no price limit changes. A trigger that is not a live exchange keeps the best-price order."""
    lcs = list(r.get("lcs") or [])
    trig = TRIGGER_BOOK.get(str((ent or {}).get("book_key") or (ent or {}).get("book") or "").strip().lower())
    if not lcs or not trig:
        r["route"] = {"trigger": trig, "rule": "best price (trigger is not a live exchange)" if lcs else "no live venue"}
        return
    first = [c for c in lcs if c["book"] == trig]
    nov = [c for c in lcs if c["book"] == "novig" and c["book"] != trig]
    rest = [c for c in lcs if c not in first and c not in nov]
    r["lcs"] = first + nov + rest
    r["lc"] = r["lcs"][0]
    r["route"] = {"trigger": trig, "rule": "trigger venue first" if first else "trigger venue off the alert price - Novig first",
                  "order": [c["book"] for c in r["lcs"]]}
    # Nov 18 (Peter, Q4): the order ACTUALLY applied. r["route"] already carried this and reached only
    # the private email, so nothing public could say whether Polymarket US gets a turn at all. Position
    # is the opportunity: a venue that is always fourth on a unit the first two fill never competes,
    # which is a routing question and not a price one.
    try:
        _ord = [c["book"] for c in r["lcs"]]
        for _b in BOOKS:
            if _b not in _ord:
                QSTAT[(_b, "routing", "absent from the route")] += 1
            else:
                _i = _ord.index(_b)
                QSTAT[(_b, "routing", "trigger (first refusal)" if _i == 0 and _b == trig
                       else f"position {_i + 1} of {len(_ord)}")] += 1
    except Exception:
        pass


def venue_rank(book):
    return VENUE_ORDER.index(book) if book in VENUE_ORDER else len(VENUE_ORDER)


def qual_price(am, book):
    """The price the ELIGIBILITY gates see. Identical to `am` everywhere except Polymarket US,
    where it is re-priced at the old, stricter taker fee so the fee correction cannot admit a bet
    that would previously have been skipped. Pure arithmetic: invert the new fee to recover the
    screen price, then re-apply the old one."""
    if book != "polymarket_us":
        return am
    if am is None:
        return None
    try:
        e = american_to_prob(am)                      # cost after the CORRECTED fee
        k = PMUS_FEE
        c = ((1 + k) - math.sqrt((1 + k) ** 2 - 4 * k * e)) / (2 * k) if k else e   # screen cost
        q = PMUS_QUAL_FEE
        v = lm.american(min(max(c + q * c * (1 - c), 0.01), 0.99))                  # old-fee cost
        return v if v is not None else None
    except Exception:
        # FAILS CLOSED (Peter, Nov 6). Returning `am` here would hand an eligibility gate the
        # PERMISSIVE 0.06 price, which is exactly the thing the freeze exists to prevent. A
        # Polymarket US candidate whose frozen basis cannot be computed is rejected, not admitted.
        return None


def cents_worse(am, c):
    """An American price c cents worse for the bettor (-109 -> -111; +105 -> +103; +101 -> -101)."""
    am = int(am)
    if am < 0:
        return am - c
    w = am - c
    return w if w >= 100 else -(100 + (100 - w))


WIN_FEE = {}   # no venue charges a fee on winnings any more: ProphetX has charged 0.025 x payout x p x (1-p) per trade since Dec 10.
# NHL is NOT on this schedule - ProphetX prices NHL on a 0.035 taker scale. sharp_monitor.net()
# carries that split; this table is used for the win-net display below, which is a non-NHL path.


def stake_for(am):
    risk = UNIT if am > 0 else UNIT * abs(am) / 100
    win = UNIT * am / 100 if am > 0 else UNIT
    return round(risk, 2), round(win, 2)


def evaluate(p, now, evs_by, mks_by_event, pos, taken=None, held=None):
    al = {"sport": (p.get("sport") or "").upper(), "game": p.get("game") or "", "bet": p.get("bet") or "",
          "start_utc": p.get("start_utc") or ""}
    dk = derive_key(p)
    out = {"play": p, "pid": pid(p["play_key"]) + (f" {pid(dk)}" if dk and dk != p["play_key"]
                                                   and p.get("source") != "rules" else "")}   # rules keep their own namespace
    text = f" {al['bet']} {p.get('market') or ''} ".lower()
    if al["sport"] in BANNED_SPORTS or any(w in text for w in BANNED_WORDS):
        return dict(out, verdict="SKIP", reason="banned market/sport")
    try:
        st = datetime.fromisoformat(al["start_utc"].replace("Z", "+00:00"))
    except Exception:
        return dict(out, verdict="SKIP", reason="no start time")
    lead = (st - now).total_seconds() / 60
    if p.get("late"):
        return dict(out, verdict="SKIP", reason="late (alert tagged late)")
    # Dec 7 (Peter, 9:11 AM: "i want same rules all the way to 5 minutes before the start"): BM1 is evaluated - take,
    # manual play or bid, the same rules - down to 5 minutes before the start. The 60-minute cutoff (MIN_LEAD_MIN) is the
    # other lanes' rule and stays theirs. A Novig bid still needs 10 minutes (5 minutes of life, gone 5 before the start).
    if lead < (BM1_REST_STOP_MIN if p.get("source") == "bm1" else MIN_LEAD_MIN):
        return dict(out, verdict="SKIP", reason=f"late ({round(lead)} min to start)")
    teams = lm.split_teams(al["game"])
    mtype, side, line, price = bc.parse_bet(al["bet"], teams, al["sport"]) if teams else (None, None, None, None)
    if not mtype or side is None or price is None:
        return dict(out, verdict="SKIP", reason="could not read the bet")
    def probe(ln):
        """Each book's ladder at one line (the books pick their nearest strike; kept only if it IS this line).
        Oct 31: the 4 books are read at the same time (ProphetX keeps its own 1/sec pace)."""
        def one(b):
            ck = md_key(b, al, mtype, side, ln, price, teams)
            if ck in MD["c"]:          # same game, same market, same side, same line, same alert
                MD["hit"] += 1         # -> the identical call; serve it instead of refetching
                return MD["c"][ck]
            MD["miss"] += 1
            t0 = time.time()   # Nov 11: per-venue call count and elapsed (PERF; measurement only)
            try:
                if b == "novig":
                    r = bc.check_alert(dict(al, bet=bet_at(al["bet"], mtype, line, ln)), evs_by, mks_by_event)
                else:
                    fn = {"prophetx": bc.px_check, "kalshi": bc.kalshi_check, "polymarket_us": pmus_check}[b]
                    r = fn(al, mtype, side, ln, price, teams)
                perf_venue(b, time.time() - t0, (r or {}).get("status") == "ok")
                # Nov 18 (Peter): count each venue's CHECK VERDICT, counts only, for the public log.
                # Polymarket US is a book Peter has money at and it has 1 scored fill all time, but the
                # per-venue stats live in the private email, so nothing visible says WHY it never wins -
                # whether it is last in VENUE_ORDER and the others fill first, whether its 0.06 taker fee
                # makes it uncompetitive after fees (both by design), or whether pmus_check cannot match
                # the game (a bug). Those need opposite responses and no number told them apart.
                VSTAT[(b, str((r or {}).get("status") or "none")[:34])] += 1
                MD["c"][ck] = r
                return r
            except Exception as ex:
                perf_venue(b, time.time() - t0, False)
                e = {"status": f"error: {str(ex)[:80]}"}
                MD["c"][ck] = e   # an error is a result too: do not hammer a failing venue per play
                return e
        books = ("novig", "prophetx", "kalshi", "polymarket_us")
        with ThreadPoolExecutor(max_workers=4) as tp:
            return dict(zip(books, tp.map(one, books)))

    with perf("probe alert line"):
        res = probe(line)   # the alert line (also what the report's book table shows)
    qstat_record(res, mtype, price)   # Nov 18: measurement only; cannot raise into the order path
    if res["novig"].get("status") == "game_not_on_novig":   # show what Novig lists that day (names only)
        day = datetime.fromisoformat(al["start_utc"].replace("Z", "+00:00")).astimezone(lm.ET).date()
        res["novig"]["seen"] = sorted({e.get("description") for e in evs_by.values()
                                       if lm.N_LEAGUE.get((e.get("league") or "").upper().strip()) == al["sport"]
                                       and datetime.fromtimestamp(e["startsTs"] / 1000, lm.ET).date() == day
                                       and (set(lm.toks(e.get("description"))) & (lm.toks(teams[0]) | lm.toks(teams[1])))})[:6]
    if res["prophetx"].get("status") == "game_not_on_prophetx":
        try:
            words = lm.toks(teams[0]) | lm.toks(teams[1])
            res["prophetx"]["seen"] = [e.get("name") for e in bc.px_events(al["sport"])
                                       if set(lm.toks(e.get("name"))) & words][:6]
        except Exception:
            pass
    out.update(mtype=mtype, side=side, line=line, price=price, lead=round(lead), books=res)
    ok_ = opposite_key(p)
    if taken and ok_ and taken(ok_):
        return dict(out, verdict="SKIP", reason="CONFLICT: the other side of this game was already taken (first side stays)")
    c = novig_conflict(al, mtype, side, teams, res["novig"], pos, mks_by_event)
    if isinstance(c, tuple) and c[0] == "unknown":   # Nov 12: cannot read an open position's side -> hold, never guess
        return dict(out, verdict="SKIP", reason=f"HELD: {c[1]} - cannot rule out a duplicate (fail closed)")
    if c == "conflict":
        return dict(out, verdict="SKIP", reason="CONFLICT: opposite side already held on Novig (first side stays)")
    if c == "duplicate":
        return dict(out, verdict="SKIP", reason="duplicate: already holding this side on Novig")
    c2 = positions.conflict(dict(al), mtype, side, teams, held or {})
    if c2:
        bn = BOOK_NAME.get(c2[1], c2[1])
        if c2[0] == "conflict":
            return dict(out, verdict="SKIP", reason=f"CONFLICT: opposite side already held on {bn} (first side stays)")
        return dict(out, verdict="SKIP", reason=f"duplicate: already holding this side on {bn}")

    # --- every nearby line on every book, converted to its EQUIVALENT price at the alert line (Peter, Oct 23)
    ladders = {}   # (book, line) -> result
    lines = [line] if (mtype == "moneyline" or line is None) else [line + d for d in (0, -0.5, 0.5, -1.0, 1.0)]
    with perf("probe nearby lines"):
        with ThreadPoolExecutor(max_workers=4) as tp:   # Oct 31: the nearby lines are probed at the same time
            probed = dict(zip(lines[1:], tp.map(probe, lines[1:])))
    for ln in lines:
        got = res if ln == line else probed[ln]
        for b, r in got.items():
            bl = book_line(r) if mtype != "moneyline" else None
            if r.get("status") == "ok" and r.get("best_price_american") is not None and \
                    (mtype == "moneyline" or (bl is not None and abs(bl - ln) < 1e-9)):
                ladders[(b, bl)] = r
    hp, hp_src = half_point(ladders, mtype, side, al["sport"])
    # Oct 27 (Peter): the bar is the alert's AFTER-FEE price (what the alert really cost), compared with each book's
    # after-fee price - before this, the alert's screen price was compared with after-fee prices, so a ProphetX alert
    # could never be matched on ProphetX itself (its 2% fee always made it ~2c worse than its own screen).
    ent0 = feed_entry(p, load_feed()) or {}
    alert_af = ent0.get("price_after_fee") if ent0.get("price_after_fee") is not None else p.get("price_after_fee")
    try:
        alert_af = int(alert_af) if alert_af is not None else price
    except Exception:
        alert_af = price
    alert_cost = american_to_prob(alert_af)
    px_tol = american_to_prob(cents_worse(alert_af, PX_TOL_CENTS)) - alert_cost   # Oct 27 ProphetX, Nov 11 Novig: may be 2c worse
    # Nov 23 (Peter, DOGS merge condition): "Only execute at the alert line and alert price or better, after applicable
    # fees. No worse-line substitutions or relaxed price tolerances." For a DOGS play the 2c allowance is ZERO on every
    # book and any line other than the alert's own is refused. Every other lane is untouched.
    strict = dogs_strict(p)
    if strict:   # Nov 25 (Peter): 2c on every Dogs book, alert line only (was 0c from Nov 23)
        px_tol = american_to_prob(cents_worse(alert_af, DOGS_TOL_CENTS)) - alert_cost

    # Dec 10 (Peter, 12:11 PM: "yes" - BM1 is "never worse than the original alert price"): BM1 takes the same ZERO
    # allowance as a 12K-fair play. Its bar is the Hard Rock alert price (bm1_entry); the 2c ProphetX/Novig allowance let a
    # BM1 take fill up to 2c worse. Carried to revalidate() through rv["fair0"], so the order-time re-check matches.
    fair0 = isinstance(p, dict) and (bool(p.get("k12_fair")) or p.get("source") == "bm1")
    if fair0:   # Dec 9 (Peter: "Pinnacle fair or better"): no cents allowance on any book
        px_tol = 0.0

    def _tolc(b):
        if fair0:   # same rule as take_tol_cents
            return 0
        return DOGS_TOL_CENTS if strict else (PX_TOL_CENTS if b in TOL_BOOKS else 0)
    floor = p.get("floor_line") if mtype in ("spread", "total") else None
    # Nov 11 (Peter, "original alert line or strictly better"): board v3 plays carry NO floor_line -
    # the board producer never writes one (0 of 1045 rows in board/calls.json), so the Oct 31
    # bet-only-at floor never bound on Lane 3. Without it, better_halfpoints could convert to a
    # WORSE line whenever an estimated half-point value (half_point(), HP_FALLBACK when the ladders
    # cannot say) appeared to compensate, with only the -130 cap behind it. A board play's floor is
    # its OWN alert line. Lane 1 is untouched: it keeps the floor its producer supplies.
    # Nov 28: "12k" added. It was absent, and a review proved the consequence: 12K is an ALL-SPREAD
    # lane, so with floor None the floor_blocked check below never fires and better_halfpoints can
    # fill at a WORSE line than the alert whenever an estimated half-point value appears to
    # compensate, with only CAP_LINE behind it. HP_FALLBACK["NFL"] is 0.030, so ~3c of apparent
    # compensation buys half a point - across 3 and 7, on an NFL-only lane. That is verbatim the
    # Board defect the note above fixed on Nov 11 and that R1, NCS and DOGS were added to. The
    # lane's own spec is "the alert line's after-fee price or better, never worse": true of rest_bid,
    # which anchors on price_after_fee, and NOT of the take path until this line changed - and the
    # take path is where the order goes first. CLAUDE.md: a name with no branch is silently dropped.
    if floor is None and mtype in ("spread", "total") and p.get("source") in ("board", "r1", "ncs", "dogs", "12k", "bm1"):   # R1, NCS, DOGS, 12K and BM1 too: their own alert line or strictly better
        floor = line
    cands, floor_blocked, no_qual_basis = [], 0, 0
    lvs_notes = []   # Nov 12: SHADOW capture of EVERY candidate and why it was rejected. Records only; no decision reads it.

    def _note(b, bl, r, why, **kw):
        try:   # `legacy` is the GATE's reason; decided_by names the rule that produced it, so a live row is never read as legacy
            lvs_notes.append(dict(book=b, line=bl, am_after_fee=r.get("best_price_american"), legacy=why,
                                  decided_by=lv_mode(), **kw))
        except Exception:
            pass
    # DIAGNOSTIC ONLY (Peter, Nov 12): a fresh Pinnacle quote is recorded for comparison and is NOT an execution gate.
    # The replacement is ALERT-ANCHORED, so it needs no outside quote; this read happens only when LINE_VALUE_PIN_READ=1.
    lv_ref = None
    if mtype in ("spread", "total") and os.environ.get("LINE_VALUE_PIN_READ") == "1":
        try:
            import line_value_ref as lvr
            lv_ref, _lvrec = lvr.pinnacle_reference(lv_pin_input(al, now, mtype, side, teams), mtype, side, al["start_utc"], now, al["sport"])
        except Exception:
            lv_ref = None
    for (b, bl), r in ladders.items():
        if floor is not None and better_halfpoints(mtype, side, floor, bl) < -1e-9:
            floor_blocked += 1   # Oct 31 (Muse): the alert's bet-only-at LINE is a hard floor, whatever the converted price
            _note(b, bl, r, "floor_blocked")
            continue
        if strict and mtype != "moneyline" and (bl is None or abs(float(bl) - float(line)) > 1e-9):
            floor_blocked += 1   # DOGS: the alert's own line only - no other line, better or worse
            _note(b, bl, r, "dogs_alert_line_only")
            continue
        hb = 0.0 if mtype == "moneyline" else better_halfpoints(mtype, side, line, bl)
        am = r["best_price_american"]
        # frozen for Polymarket US, identical elsewhere. The ladder now carries it directly; the
        # arithmetic inversion stays only as a fallback for a checker that has not been updated.
        am_q = r.get("best_price_american_qual")
        if am_q is None:
            am_q = qual_price(am, b)
        if am_q is None:                              # FAILS CLOSED: no frozen basis -> no candidate
            no_qual_basis += 1
            _note(b, bl, r, "no_frozen_basis")
            continue
        tol = px_tol if b in TOL_BOOKS else 0.0
        if strict:
            tol = px_tol   # Nov 25 (Peter): DOGS - 2c after fees on every book in its route
        if lv_mode() == "live" and mtype in ("spread", "total"):
            # REPLACEMENT PATH (Peter's switch). One shared convert() supplies the credit for this gate, the order threshold
            # below and the recheck in revalidate(). Unsupported conversions are skipped with their named reason - never the
            # old constant. The credit is expressed in the legacy gate's units so c_eq / thr keep ONE formula below.
            cv = lvcalc.convert(al["sport"], mtype, side, line, alert_af, bl, am_q, b, _tolc(b),
                                cents_worse, lv_ref, CAP_LINE)   # CAP_LINE: the effective maximum is never looser than the cap
            if cv["status"] != "ok":
                _note(b, bl, r, "lv_unsupported:" + str(cv.get("reason")), hb=hb)
                continue
            # ---------------------------------------------------------------- Nov 13 (Peter)
            # "Prevent the 2-cent tolerance from overriding a failed line-adjusted value check.
            #  First evaluate the replacement line and price WITHOUT tolerance. If the replacement
            #  is worse than the alert's line-adjusted value, REFUSE. Tolerance must not reverse a
            #  failed eligibility decision."
            #
            # Substituting lv_credit() into the gate below, the comparison reduces to
            #     prob(am_q) <= cv["max_prob"]
            # with `tol` cancelling out entirely - so tolerance reaches this decision ONLY through
            # convert(), which was handed PX_TOL_CENTS and widened max_prob. The check is therefore
            # re-run against a ZERO-tolerance conversion, and a replacement that fails it is refused
            # before tolerance is ever consulted.
            #
            # SCOPE: replacements only. At the ALERT's own line this is identical to the old gate,
            # so Peter's Oct 27 allowance - ProphetX and Novig may fill up to 2c worse than the
            # alert - is preserved exactly as it was. What is removed is tolerance STACKING on top
            # of a line concession: a worse line AND a worse price, each individually inside a
            # bound, together landing past the alert's value.
            #
            # MEASURED on the Nov 13 Knicks/Pacers play: alert Under 219.5 at -115 after fee, Novig
            # offering Under 218.5 at -104. Price gain +2.508 pts; one full point of line costs
            # 2.700 pts at half_point()'s own clamp FLOOR, the most favourable value the model
            # permits. Net -0.192 pts - worse - yet it passed, because the 2c allowance lifted the
            # ceiling by 0.429 pts. It now fails here. The same play at +102 gains 3.983 pts and
            # passes on its own merits, with no tolerance needed.
            _repl = bl is not None and abs(float(bl) - float(line)) > 1e-9
            if _repl and _tolc(b):
                cv0 = lvcalc.convert(al["sport"], mtype, side, line, alert_af, bl, am_q, b, 0,
                                     cents_worse, lv_ref, CAP_LINE)
                if cv0["status"] != "ok":
                    _note(b, bl, r, "lv_unsupported_notol:" + str(cv0.get("reason")), hb=hb)
                    continue          # cannot value it without tolerance -> cannot accept it
                if american_to_prob(am_q) > cv0["max_prob"] + 1e-9:
                    _note(b, bl, r, "lv_value_gate_no_tol", hb=hb,
                          c_eq_q=round(american_to_prob(am_q) - lv_credit(cv0, alert_cost, 0.0), 6))
                    continue
            credit = lv_credit(cv, alert_cost, tol)
            lv_cap = cv["effective_max_am_after_fee"]     # the exact maximum, cap included; thr is rounded from it below
        else:
            credit = hb * hp                              # legacy: half-points better times the half-point value
            lv_cap = None
        c_eq = american_to_prob(am) - credit
        c_eq_q = american_to_prob(am_q) - credit      # what the eligibility gates compare
        if c_eq_q > alert_cost + tol + 1e-9:          # gate on the frozen price, never the improved one
            _note(b, bl, r, "price_gate", hb=hb, c_eq_q=round(c_eq_q, 6))
            continue
        thr = lm.american(min(max(alert_cost + tol + credit, 0.01), 0.99))   # worst acceptable real price at this line
        if lv_cap is not None:
            # CONSERVATIVE rounding to the venue's increment: the stored order limit is never LOOSER than the calculated
            # maximum (lm.american() can round up to a cent the wrong way - measured on the first live run, Nov 12).
            thr = lvcalc.limit_price(lv_cap)
        if mtype in ("spread", "total") and thr is not None:
            thr = max(thr, CAP_LINE)   # Oct 28: never fill below the -130 after-fee cap, whatever the line conversion says
        # the liquidity gate reads the FROZEN per-level price, never the corrected one
        avail = sum(d for a, d in levels(b, r, qual=True) if a is not None and thr is not None and a >= thr)
        if avail <= 0:
            _note(b, bl, r, "no_depth_at_thr", hb=hb, c_eq_q=round(c_eq_q, 6), thr=thr)
            continue
        _note(b, bl, r, "qualified", hb=hb, c_eq_q=round(c_eq_q, 6), thr=thr, avail=round(avail, 2))
        shown = r.get("best_price_american_displayed")
        cands.append({"book": b, "line": bl, "am": am, "shown": int(shown) if shown is not None else am, "eq": lm.american(min(max(c_eq, 0.01), 0.99)), "c_eq": c_eq, "g_credit": credit, "g_tol": tol, "g_alert_cost": alert_cost,
                      "am_q": am_q,
                      "hb": hb, "avail": avail, "thr": thr, "buy": r.get("buy_levels") or [],
                      "ids": {k: r.get(k) for k in ("kalshi_buy", "market_slug", "long_side", "outcome_id") if r.get(k) is not None}})
    try:   # Nov 12: line-value SHADOW record (inputs a replay needs). Observation only: swallowed on any failure.
        if os.environ.get("LINE_VALUE_SHADOW", "1") != "0":
            out["lvs"] = lvsh.build(
                {"play_key": p.get("play_key"), "source": p.get("source"), "sport": al["sport"], "mtype": mtype,
                 "side": side, "alert_line": line, "alert_af": alert_af, "tol_cents": PX_TOL_CENTS,
                 "tol_books": TOL_BOOKS, "hp": hp, "hp_src": hp_src, "floor": floor, "cap_am": CAP_LINE,
                 "now_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "now_dt": now, "start_utc": al["start_utc"],
                 "pin": lv_pin_input(al, now, mtype, side, teams)},
                [{"book": b, "line": bl, "am_after_fee": r.get("best_price_american"),
                  "shown": r.get("best_price_american_displayed"), "am_q": r.get("best_price_american_qual"),
                  "levels": [[a, d] for a, d in levels(b, r)][:4],
                  "opp_am_after_fee": r.get("opp_am_after_fee"), "read_utc": r.get("read_utc")}   # None until a checker supplies the other side
                 for (b, bl), r in ladders.items()],
                lvs_notes, cents_worse)
    except Exception as _lx:   # recorded, not hidden: the ledger row says capture failed and why (still never raises)
        out["lvs"] = {"error": f"{type(_lx).__name__}: {str(_lx)[:80]}"}
    # Nov 29 (Peter, "again"). rest_revalidate() refuses a resting bid with no r["reval"], and reval
    # was recorded ONLY on the WOULD PLACE return below. But a resting bid exists for exactly the
    # plays that are NOT takeable now - the price-miss SKIPs - so every rest-only bid since the Nov 26
    # maker re-read has failed closed: "no revalidation basis recorded". MEASURED: Board V4, NBA
    # Boston vs San Antonio Over 214.5 (-104), refused on Novig AND Kalshi at 10:06 ET.
    # One dict, built once, attached to the price misses and the take alike: same inputs, no drift.
    _reval = {"al": al, "mtype": mtype, "side": side, "price": price, "teams": teams,
              "line": line, "alert_af": alert_af, "alert_cost": alert_cost,
              "px_tol": px_tol, "strict": strict, "fair0": fair0, "hp": hp, "lv_mode": lv_mode(),
              "lv_ref": (dict(lv_ref.__dict__) if lv_ref is not None else None)}   # plain dict: JSON-safe
    if not cands:
        if no_qual_basis:
            return dict(out, verdict="SKIP", reason=f"no frozen qualification price on "
                                                    f"{no_qual_basis} candidate(s) - rejected safely")
        if not ladders:
            return dict(out, verdict="SKIP", reason="no book lists this market near the alert line")
        if floor_blocked and floor_blocked == len(ladders):
            return dict(out, verdict="SKIP", reason=f"no fill - blocked by bet-only-at floor ({fmt_line(mtype, floor)})")
        if strict:
            return dict(out, reval=_reval, verdict="SKIP", reason=f"price: nothing at {cents_worse(alert_af, DOGS_TOL_CENTS):+d} or better "
                                                    f"after fees at the alert line {fmt_line(mtype, line)} (DOGS: alert "
                                                    f"{alert_af:+d}, {DOGS_TOL_CENTS}c tolerance, no other line)")
        return dict(out, reval=_reval, verdict="SKIP", reason=f"price: nothing at or better than {alert_af:+d} after fees "
                                                f"({'/'.join(TOL_BOOKS)}: {cents_worse(alert_af, PX_TOL_CENTS):+d}) at {fmt_line(mtype, line)} "
                                                f"(equivalent, after fees; half point = {hp * 100:.1f}c {hp_src})"
                                                + (f"; {floor_blocked} line(s) blocked by bet-only-at floor "
                                                   f"({fmt_line(mtype, floor)})" if floor_blocked else ""))
    # the -130 cap applies to the FROZEN price too, so the correction cannot lift a bet over it
    capped = [c for c in cands if not (mtype in ("spread", "total") and c["am_q"] < CAP_LINE)]
    if not capped:
        best = min(cands, key=lambda c: c["c_eq"])
        return dict(out, reval=_reval, verdict="SKIP", reason=f"price cap: best take is {best['book']} {best['am']:+d} at "
                                                f"{fmt_line(mtype, best['line'])}, worse than {CAP_LINE}")
    # best equivalent price; tie -> better line; still tied -> the fixed documented venue order
    capped.sort(key=lambda c: (round(c["c_eq"], 6), -c["hb"], venue_rank(c["book"])))
    # stake is sized on the price on the book's screen (Peter, Oct 25: same as ntfy and Muse); routing/cap stay after-fee
    full = [c for c in capped if c["avail"] >= stake_for(c["shown"])[0]]
    pick = (full or capped)[0]
    risk, win = stake_for(pick["shown"])
    nets = round(win - (0.025 * risk * win / (risk + win) if pick["book"] == "prophetx" and risk + win > 0 else 0), 2)   # ProphetX trade fee
    pxc = next((c for c in capped if c["book"] == "prophetx"), None)
    # Oct 28 (Peter): phase-1 live fills on the best after-fee price among the LIVE books
    # (ProphetX keeps its 2c; Novig gets the same 2c from Nov 11 - see TOL_BOOKS)
    lcs = [c for c in capped if c["book"] in LIVE_BOOKS]
    # Same dropped name, same tuple: without "12k" this asked unit_for(None) = Lane 1's $300 for a
    # 12K play instead of K12_UNIT $200, overstating the availability a candidate needs to count as
    # full. Conservative in direction, wrong in fact, and fixed in the same edit as the floor.
    _u = (bm1_unit(p) if p.get("source") == "bm1" else
          unit_for(p.get("source") if p.get("source") in ("board", "r1", "ncs", "dogs", "12k") else None))
    lfull = [c for c in lcs if c["avail"] >= live_stake(c["shown"], _u)[0]]
    lc = (lfull or lcs)[0] if lcs else None
    return dict(out, verdict="WOULD PLACE", book=pick["book"], american=pick["am"], shown=pick["shown"], take_line=pick["line"],
                px=({"am": pxc["am"], "shown": pxc["shown"], "line": pxc["line"], "avail": pxc["avail"], "thr": pxc["thr"],
                     "buy": pxc["buy"]} if pxc else None),
                lc=({"book": lc["book"], "am": lc["am"], "shown": lc["shown"], "line": lc["line"], "avail": lc["avail"],
                     "thr": lc["thr"], "buy": lc["buy"], "ids": lc["ids"]} if lc else None),
                lcs=[{"book": c["book"], "am": c["am"], "shown": c["shown"], "line": c["line"], "avail": c["avail"],
                      "thr": c["thr"], "buy": c["buy"], "ids": c["ids"]} for c in lcs],
                equiv=pick["eq"], hp=hp, hp_src=hp_src, risk=risk, to_win=win, nets=nets,
                # Nov 29 (Peter, VALUE LAB execution grade): the gate's OWN numbers for every candidate it
                # accepted - line credit, tolerance and alert cost, all as implied probability - keyed
                # book|line. Reporting only; nothing reads it to decide. Without it a fill at a different line
                # than the alert cannot be graded truthfully, because the credit the gate gave that line is
                # not recoverable afterwards.
                grade_basis={f"{c['book']}|{c['line']}": {"credit": round(c["g_credit"], 6), "tol": round(c["g_tol"], 6),
                                                           "alert_cost": round(c["g_alert_cost"], 6)} for c in capped},
                fillable=round(min(pick["avail"], risk), 2), partial=pick["avail"] < risk,
                others=[c for c in capped if c is not pick][:5],
                # Nov 11 (Peter, check 8): what revalidate() needs to RE-READ the chosen venue at
                # order time. probe() is a closure inside evaluate, so the inputs are stashed here
                # rather than reconstructed at the order site - reparsing is where drift creeps in.
                reval=_reval)


def fmt_line(mtype, ln):
    if mtype == "moneyline" or ln is None:
        return "ML"
    return f"{ln:+g}" if mtype == "spread" else f"{ln:g}"


def bet_at(bet, mtype, alert_line, ln):
    """The alert text with its line swapped (Novig's checker reads the line from the bet text)."""
    if mtype == "moneyline" or alert_line is None or ln == alert_line:
        return bet
    old = f"{alert_line:+g}" if mtype == "spread" else f"{alert_line:g}"
    new = f"{ln:+g}" if mtype == "spread" else f"{ln:g}"
    return bet.replace(old, new, 1) if old in bet else bet.replace(f"{abs(alert_line):g}", f"{abs(ln):g}", 1)


def better_halfpoints(mtype, side, alert_line, bl):
    """How many half points better (+) or worse (-) the book's line is for this side."""
    if alert_line is None or bl is None:
        return 0.0
    d = (bl - alert_line) if (mtype == "spread" or side == "UNDER") else (alert_line - bl)
    return d / 0.5


HP_FALLBACK = {"NBA": 0.027, "NCAAB": 0.030, "NFL": 0.030, "NCAAF": 0.028, "NHL": 0.09, "MLB": 0.07}


def half_point(ladders, mtype, side, sport):
    """Value of a half point (probability) from the live ladders: price gap between adjacent lines on the same book.
    Median across books, kept within 0.5x-2x of the standard value; standard value when the ladders can't say."""
    fb = HP_FALLBACK.get(sport, 0.03)
    if mtype == "moneyline":
        return 0.0, ""
    gaps = []
    by_book = {}
    for (b, bl), r in ladders.items():
        by_book.setdefault(b, {})[bl] = american_to_prob(r["best_price_american"])
    for b, m in by_book.items():
        ls = sorted(m)
        for x, y in zip(ls, ls[1:]):
            if abs((y - x) - 0.5) < 1e-9:
                gaps.append(abs(m[y] - m[x]))
    if not gaps:
        return fb, "(standard)"
    gaps.sort()
    g = gaps[len(gaps) // 2]
    return min(max(g, fb / 2), fb * 2), f"(live, {len(gaps)} gap{'s' if len(gaps) > 1 else ''})"


def levels(book, r, qual=False):
    """[(American price after fees, dollars)] from a checker's ladder.

    qual=True returns the FROZEN eligibility price per level (Peter, Nov 6). Every gate - threshold,
    liquidity, full size, partial size and the -130 cap - reads this one, so a fee correction can
    never lift a level over a gate it previously failed. Identical to the economic price on every
    venue except Polymarket US."""
    out = []
    # FAILS CLOSED for Polymarket US (Peter, Nov 6): when a frozen price is missing we contribute
    # NO liquidity from that level rather than falling back to the permissive economic price.
    strict = bool(qual) and book == "polymarket_us"
    for x in r.get("buy_levels") or []:
        if qual:
            a = x.get("american_after_fee_qual")
            if a is None:
                if strict:
                    continue                          # no frozen basis -> this level does not count
                a = x.get("american_after_fee", x.get("american"))
        else:
            a = x.get("american_after_fee", x.get("american"))
        out.append((a, x.get("dollars") or 0))
    if not out:
        if qual:
            b = r.get("best_price_american_qual")
            if b is None and strict:
                return []                             # no frozen basis at all -> no liquidity
            if b is None:
                b = r.get("best_price_american")
        else:
            b = r.get("best_price_american")
        if b is not None:
            out.append((b, r.get("dollars_at_alert_price_or_better") or 0))
    return out


# ---------------------------------------------------------------- report
def bet_text(r, ln, am):
    """'Houston Cougars +7.5 -130' / 'Over 55.5 -127' / 'Spurs ML +110'"""
    p, mt, side = r["play"], r.get("mtype"), r.get("side")
    teams = lm.split_teams(p.get("game") or "") or ("", "")
    who = side.title() if side in ("OVER", "UNDER") else (teams[side] if isinstance(side, int) else "?")
    ln_s = "ML" if mt == "moneyline" else (f"{ln:+g}" if mt == "spread" else f"{ln:g}")
    return f"{who} {ln_s} {am:+d}"


def short(r):
    return bet_text(r, r.get("take_line"), r["american"]).replace(" ML ", " ")


BOOK_NAME = {"novig": "Novig", "prophetx": "ProphetX", "kalshi": "Kalshi", "polymarket_us": "Polymarket US",
             "tracker": "Muse tracker (Peter's open bets)"}


def src_tag(p):
    return ("[coded rules] " if p.get("source") == "rules" else "[board Lane 3] " if p.get("source") == "board"
            else "[R1] " if p.get("source") == "r1"
            else "[NCS] " if p.get("source") == "ncs"
            else "[DOGS] " if p.get("source") == "dogs"
            else (((K12_NHL_TAG() if k12_league(p) == "NHL" else f"[12K {'v3' if p.get('k12_v3') else 'v2'} NFL T{p.get('k12_tier')}] ") if p.get("k12_v2")
                   else "[12K] ")) if p.get("source") == "12k"   # Nov 28: absent, a 12K push carried NO lane tag
            else "[BM1] " if p.get("source") == "bm1"
            else "[Lane 2 dry run] " if p.get("source") == "lane2"
            else ("[Muse] " if SOURCE == "both" else ""))


def lag_text(p, now=None):
    try:
        t = datetime.fromisoformat(p["alert_utc"].replace("Z", "+00:00"))
        return f"{((now or datetime.now(timezone.utc)) - t).total_seconds() / 60:.0f} min after the alert"
    except Exception:
        return ""


def plain(r):
    p = r["play"]
    txt = _plain(r)
    return "  - " + src_tag(p) + (txt[4:] if txt.startswith("  - ") else txt)


def _plain(r):
    p = r["play"]
    game = p.get("game") or ""
    if r["verdict"] == "WOULD PLACE":
        moved = r.get("mtype") != "moneyline" and r.get("take_line") is not None and abs(r["take_line"] - r["line"]) > 1e-9
        s = (f"  - {bet_text(r, r.get('take_line'), r.get('shown', r['american']))} on {BOOK_NAME.get(r['book'], r['book'])}: "
             f"risk {money(r['risk'])} to win {money(r['to_win'])}"
             + (f" (nets {money(r['nets'])} after fee)" if r.get("nets") is not None and r["nets"] < r["to_win"] else "")
             + f".  ({p.get('sport')} {game})")
        s += f"\n      Alert was {p.get('bet')}" + (f"; this line is worth {r['equiv']:+d} at the alert number." if moved else ".")
        if r.get("partial"):
            s += f" Only {money(r['fillable'])} available at that price, so it would be a partial bet."
        return s
    return f"  - {p.get('bet')}  ({p.get('sport')} {game}): {plain_reason(r['reason'])}"


def plain_reason(reason):
    rl = reason.lower()
    if rl.startswith("price cap"):
        return "price is worse than -130."
    if rl.startswith("price"):
        return "the price is gone (nothing at the alert number or better, after fees)."
    if rl.startswith("line"):
        return "the line has moved away on every book."
    if rl.startswith("late"):
        return "too close to start (under 60 min)."
    if rl.startswith("conflict"):
        return "you already have the OTHER side of this game (first side stays)."
    if rl.startswith("duplicate"):
        return "you already have this bet."
    if rl.startswith("banned"):
        return "banned market (tennis, UFC, soccer, 1H/1Q, props or parlays)."
    return reason


def order_note(o):
    if not o or o.get("status") == "dry":
        return ""
    if o["status"] == "placed":
        return (f"  [PLACED: ${o.get('filled_stake') or 0:,.2f} filled" + (f" at {o['avg_price']:+d}" if o.get("avg_price") else "")
                + f", asked ${o.get('asked_stake') or 0:,.2f}, order {o.get('order_id')}]")
    return f"  [{o['status'].upper()}: {o.get('reason')}]"


def money(x):
    return f"${x:,.0f}"


def fmt(r):
    p = r["play"]
    dk = derive_key(p)
    if r["verdict"] == "HELD":   # no xpid token: the play stays new and is retried next run
        return f"HELD  [{held_tok(dk or p['play_key'])}] {p.get('sport')} {p.get('game')} | {p.get('bet')}\n      reason: {r['reason']}"
    rested = ((r.get("live") or {}).get("rest") or {}).get("status") == "placed"   # Oct 28: a resting bid takes the side too
    if order_retryable(r):
        # Nov 11 (Peter, "retry"): refused with nothing placed, so NO xpid and NO xwp - the play
        # stays new for the next run and the opposite side stays free, because neither a bet nor a
        # side was actually taken. Only the alert-suppressing token is written.
        # Nov 18 (Peter: "Still getting this why" - SAME PLAY attempts 3 and 4, one a minute, on a
        # Jazz/Lakers Under the daily stop was refusing). The token was written under derive_key(p),
        # but live_play_alert looks it up through handled_keys(p) - and for source "rules" (LANE 1)
        # and "lane2" that returns the play_key ALONE. Written under one key, searched under another,
        # so the match never happened and the alert repeated every run until tip-off. Phase 1 is the
        # lane this hits, which is why it survived: the other lanes' handled_keys includes derive_key.
        # The mirror image of the Nov 12 note above, where the guards tested derive_key and the row
        # stored only the raw key. Choosing the key by the SAME rule as handled_keys is what keeps
        # the write and the read in one namespace.
        tag = retry_tok(p["play_key"] if p.get("source") in ("rules", "lane2") else (dk or p["play_key"]))
    else:
        tag = r["pid"] + (f" {wp(dk)}" if ((r["verdict"] == "WOULD PLACE" or rested) and dk and p.get("source") not in ("rules", "lane2")) else "")   # Nov 4: a Lane 2 dry-run row never marks a side as taken
    head = f"{src_tag(p)}[{tag}] {p.get('sport')} {p.get('game')} | {p.get('bet')}"
    if p.get("source") == "rules":
        head += f"\n      decided {lag_text(p)}; flags (never veto): {'; '.join(p['rules'].get('flags') or []) or '-'}"
    if r["verdict"] == "SKIP":
        return f"SKIP  {head}\n      reason: {r['reason']}"
    moved = r["mtype"] != "moneyline" and r.get("take_line") is not None and abs(r["take_line"] - r["line"]) > 1e-9
    s = (f"WOULD PLACE  {head}\n      {r['book']} {fmt_line(r['mtype'], r.get('take_line'))} at {r['american']:+d} after fees"
         + (f" (= {r['equiv']:+d} at {fmt_line(r['mtype'], r['line'])}; half point {r['hp'] * 100:.1f}c {r['hp_src']})" if moved else "")
         + f" | screen {r.get('shown', r['american']):+d} | risk {money(r['risk'])} to win {money(r['to_win'])}"
         + (f" (nets {money(r['nets'])})" if r.get("nets") is not None and r["nets"] < r["to_win"] else "")
         + (f" | only {money(r['fillable'])} fillable at an equivalent price (partial)" if r["partial"] else ""))
    if r.get("others"):
        s += "\n      next best: " + ", ".join(f"{c['book']} {fmt_line(r['mtype'], c['line'])} {c['am']:+d} (= {c['eq']:+d}, "
                                             f"{money(c['avail'])})" for c in r["others"])
    return s


def book_lines(r):
    out = []
    for b in BOOKS:
        x = (r.get("books") or {}).get(b) or {}
        if x.get("status") == "ok":
            ln = x.get("line", x.get("novig_line", x.get("prophetx_line")))
            out.append(f"        {b:<14} best {x.get('best_price_american')} line {ln}{'' if x.get('exact_line') else ' (not exact)'}"
                       f" | {money(x.get('dollars_at_alert_price_or_better') or 0)} at alert price or better")
        else:
            out.append(f"        {b:<14} {x.get('status', 'not checked')}"
                       + (f" | listed: {'; '.join(str(v) for v in x['seen'])}" if x.get("seen") else ""))
    return out


# ---------------------------------------------------------------- PERF (Nov 11, Peter: instrument
# the silent block). A run's own log showed 465 of 596 seconds inside ONE gap with no output, so
# where the time goes was a guess. This records elapsed seconds per operation and CALL COUNTS per
# venue, and prints them at the end of the run. Counts and seconds only - no amounts, so it is safe
# in the public Actions log. Pure measurement: nothing here feeds a decision.
# ---------------------------------------------------------------- per-run market-data cache
# Nov 11 (Peter): "avoid repeatedly fetching the same game across Phase 1, Board v3 and R1" and
# "cache reusable market data within each run without using stale quotes for order submission".
#
# evaluate() probes 5 lines x 4 books PER PLAY. When one game qualifies in more than one lane - an
# NBA total under can be a Phase 1 play AND a Board v3 play - every one of those reads is repeated.
#
# SOUNDNESS. The key is every input the readers actually use. bc.px_check / kalshi_check /
# pmus_check read al["sport"], al["start_utc"], al["bet"], teams, mtype, side, line AND price -
# price matters because ladder_result() derives dollars_at_alert_price_or_better from it. Equal keys
# therefore mean equal arguments, so a cached value is the value the call would have returned.
#
# ORDER TIME IS NEVER CACHED. revalidate() goes through reread_book(), which calls the readers
# directly and never consults this cache, so the price, depth and market status behind an actual
# order are always read fresh. The cache serves EVALUATION only, which is exactly the line Peter
# drew.
MD = {"c": {}, "hit": 0, "miss": 0}


def md_key(b, al, mtype, side, ln, price, teams):
    return (b, al.get("sport"), al.get("start_utc"), al.get("bet"), mtype, side,
            None if ln is None else round(float(ln), 2), price, tuple(teams or ()))


PERF = {"t": collections.OrderedDict(), "n": collections.Counter(), "venue": collections.Counter(),
        "venue_s": collections.Counter(), "err": collections.Counter()}

_PHT0 = time.time()
_PH = {"prev": 0.0}

POSW = {}   # per-venue wall time of the WHOLE positions function, entry to exit


def _timed_pos(name, fn):
    """Wrap a position read so its total wall time is recorded, whatever it does inside.

    Nov 12 (Peter): the four reads run in one ThreadPoolExecutor under a single perf bracket, so a
    venue that takes six minutes and three that take under a second are indistinguishable in the
    report. Timing the callable itself catches everything the per-call venue counters miss - sleeps,
    snapshot refresh waits, retry loops, pagination, cache lookups.

    Measurement only. It returns exactly what fn returns and swallows nothing: an exception
    propagates unchanged, so fail-closed behaviour on an unreadable venue is untouched."""
    def go():
        t0 = time.time()
        try:
            return fn()
        finally:
            POSW[name] = POSW.get(name, 0.0) + (time.time() - t0)
    return go


def _phase(what):
    """Wall-clock timeline of main(), printed LIVE. Measurement only - changes and gates nothing.

    Nov 12 (Peter, "measure the missing 617 seconds"): PERF accounted for 309s of a 926-second
    pass 2. The other 67% had NO bracket at all, so the bottleneck could not be named from the
    counters - and naming it from the lines that WERE printed is the mistake this repo has four
    entries about. PERF measures the calls someone thought to wrap; this measures the GAPS between
    them, which is where the missing time has to be.

    Printed immediately rather than accumulated, for the same reason signal_alerts' _mark() is: a
    run that dies partway through must still show how far it got. Counts and seconds only."""
    at = time.time() - _PHT0
    print(f"  phase: {at:7.1f}s total, {at - _PH['prev']:7.1f}s for {what}", flush=True)
    _PH["prev"] = at


class perf:
    """with perf('label'): ... - accumulates elapsed seconds and a count under that label.

    Nov 11: optional n, for a block that does n units of work in one bracket (one Gmail search per
    candidate play, say). The report then shows the real call count instead of x1, which is what
    makes a per-item cost readable."""

    def __init__(self, label, n=1, rollup=False):
        self.label = label
        self.n = n
        # rollup: this bracket ENCLOSES other brackets, so its seconds are a superset of theirs.
        # Reported, but excluded from the percentage denominator - otherwise the same seconds are
        # counted twice and every other row's share is understated (Nov 11: evaluate encloses the
        # probes, and a duplicated label on the registry read read as "bot_orders runs twice").
        self.rollup = rollup

    def __enter__(self):
        self.t0 = time.time()
        return self

    def __exit__(self, *a):
        d = time.time() - self.t0
        PERF["t"][self.label] = PERF["t"].get(self.label, 0.0) + d
        PERF["n"][self.label] += self.n
        if self.rollup:
            PERF.setdefault("roll", set()).add(self.label)
        return False


def perf_venue(book, secs, ok=True):
    """One venue read: its elapsed seconds and whether it came back usable."""
    PERF["venue"][book] += 1
    PERF["venue_s"][book] += secs
    if not ok:
        PERF["err"][book] += 1


def perf_report():
    """One block at the end of the run. Slowest operation first."""
    out = ["PERF (seconds and call counts only; measurement, never a gate)"]
    roll = PERF.get("roll") or set()
    tot = sum(v for k, v in PERF["t"].items() if k not in roll) or 1.0
    for lab, sec in sorted(PERF["t"].items(), key=lambda kv: -kv[1]):
        if lab in roll:   # a superset of the brackets inside it: shown, not counted
            out.append(f"  {lab:<34} {sec:8.1f}s  (rollup)  x{PERF['n'][lab]}")
        else:
            out.append(f"  {lab:<34} {sec:8.1f}s  {100 * sec / tot:5.1f}%  x{PERF['n'][lab]}")
    out.append(f"  {'MEASURED TOTAL (excl. rollups)':<34} {tot:8.1f}s")
    if MD["hit"] or MD["miss"]:
        tot = MD["hit"] + MD["miss"]
        out.append(f"  market-data cache: {MD['hit']} hit / {MD['miss']} fetched "
                   f"({100 * MD['hit'] / max(tot, 1):.0f}% of {tot} reads served from cache)")
    if PERF["venue"]:
        out.append("  venue reads (calls / seconds / unusable):")
        for b, n in PERF["venue"].most_common():
            out.append(f"    {b:<16} {n:5d} calls  {PERF['venue_s'][b]:7.1f}s  "
                       f"{PERF['venue_s'][b] / max(n, 1):5.2f}s each  {PERF['err'][b]} unusable")
    return "\n".join(out)


MKT = {"evs": None, "mks": None}   # the market map main() built this run; revalidate() needs it for Novig


def reread_book(book, ln, rv):
    """One venue's CURRENT ladder at one line, using the same readers probe() uses.
    probe() is a closure inside evaluate(), so this mirrors its `one(b)` rather than reparsing."""
    al, mtype, side, price, teams = rv["al"], rv["mtype"], rv["side"], rv["price"], rv["teams"]
    if book == "novig":
        if MKT["evs"] is None or MKT["mks"] is None:
            return None
        return bc.check_alert(dict(al, bet=bet_at(al["bet"], mtype, rv["line"], ln)), MKT["evs"], MKT["mks"])
    fn = {"prophetx": bc.px_check, "kalshi": bc.kalshi_check, "polymarket_us": pmus_check}.get(book)
    return fn(al, mtype, side, ln, price, teams) if fn else None


def revalidate(r, stake=None):
    """Nov 11 (Peter, check 8): re-read the CHOSEN venue's own book immediately before submitting.

    Before this the only order-time re-read was Pinnacle fair (the Nov 3 price check). The venue's
    own price, depth and market status came from evaluate(), which on a 30-minute workflow running
    up to 3 catch-up passes can be many minutes stale - the order could be sent against a book that
    had moved, thinned, or closed.

    Returns (ok, why, fresh). `fresh` is the re-read ladder row, so the order is sized from CURRENT
    levels, not the stale ones. The bar is the IDENTICAL gate the play qualified under: the frozen
    qualification price, the stored px_tol (so ProphetX and Novig keep their 2c and nobody else
    gets any), the same line, and the -130 cap.

    FAILS CLOSED everywhere: unreadable venue, closed or missing market, a move to another line, a
    price worse than the gate, no frozen basis, or no depth at the threshold all mean NO ORDER.
    Depth short of the full stake is NOT a refusal - it flows to the existing partial-fill shrink,
    so a full fill is still never assumed."""
    lv, rv = r.get("live") or {}, r.get("reval") or {}
    book, ln = lv.get("book"), lv.get("line")
    if not rv or not book:
        return False, "no revalidation basis recorded - fail closed", None
    mtype = rv.get("mtype")
    if mtype != "moneyline" and ln is None:
        return False, "no line to revalidate against - fail closed", None
    try:
        fresh = reread_book(book, ln, rv)
    except Exception as ex:
        return False, f"{book} could not be re-read before the order ({str(ex)[:60]}) - fail closed", None
    if not fresh or fresh.get("status") != "ok":
        return False, (f"{book} is not quoting this market at order time "
                       f"({(fresh or {}).get('status', 'unreadable')}) - fail closed"), None
    am = fresh.get("best_price_american")
    if am is None:
        return False, f"{book} has no price at order time - fail closed", None
    if mtype != "moneyline":
        bl = book_line(fresh)
        if bl is None or abs(bl - ln) > 1e-9:
            return False, (f"{book} moved off {fmt_line(mtype, ln)} before the order "
                           f"(now {fmt_line(mtype, bl)}) - fail closed"), None
    am_q = fresh.get("best_price_american_qual")
    if am_q is None:
        am_q = qual_price(am, book)
    if am_q is None:
        return False, f"{book} has no frozen qualification price at order time - fail closed", None
    tol = rv.get("px_tol", 0.0) if (rv.get("strict") or book in TOL_BOOKS) else 0.0
    _tc = DOGS_TOL_CENTS if rv.get("strict") else (PX_TOL_CENTS if book in TOL_BOOKS else 0)   # DOGS: 2c, every book (Nov 25)
    if rv.get("fair0"):   # Dec 9: a 12K play priced at Pinnacle fair - no allowance on any book (Dec 10: and BM1)
        _tc = 0
    if rv.get("strict") and mtype != "moneyline" and abs(float(ln) - float(rv["line"])) > 1e-9:
        return False, f"{book}: DOGS orders only at the alert line {fmt_line(mtype, rv['line'])} - fail closed", None
    # Nov 11 FIX: compare the EQUIVALENT price at the alert line, exactly as evaluate()'s gate does
    # (c_eq_q = american_to_prob(am_q) - hb * hp). Before this the raw price at the CHOSEN line was
    # compared against the bar for the ALERT line, with the half-point credit dropped. A better line
    # always carries a worse raw price - that is why it is worth taking - so this refused EVERY play
    # that routed to a better line whenever the improvement outran the 2c allowance. PROVEN on the
    # Nov 11 Denver vs Memphis play from its own ledger row: "now -111, allowed -102" was -111 at
    # 231.5 judged against the 230.5 bar, when its own threshold was -118 and its equivalent at the
    # alert line was +104 against an alert of -100. (The Lakers refusal that day is NOT this bug:
    # -130 against a -121 alert sat inside the 2c allowance even raw. Its reason was never
    # recovered - the run logs had expired - so it stays an open item rather than a second example.)
    # hp is the stored evaluate-time value, so the bar stays the IDENTICAL one the play qualified
    # under; hb is recomputed from the alert line to the re-read line, which book_line() has just
    # confirmed is still the chosen line.
    hb = 0.0 if mtype == "moneyline" else better_halfpoints(mtype, rv.get("side"), rv["line"], ln)
    if rv.get("lv_mode") == "live" and mtype in ("spread", "total"):
        # REPLACEMENT PATH: the SAME convert() with the SAME stored reference the play qualified under
        cv = lvcalc.convert((rv.get("al") or {}).get("sport"), mtype, rv.get("side"), rv["line"], rv["alert_af"], ln, am_q, book,
                            _tc, cents_worse,
                            lvcalc.Reference(**rv["lv_ref"]) if rv.get("lv_ref") else None, CAP_LINE)
        if cv["status"] != "ok":
            return False, f"{book}: line conversion unsupported at order time ({cv.get('reason')}) - fail closed", None
        # Nov 13 (Peter): the SAME no-tolerance value check evaluate() now applies, repeated here so
        # the order-time bar cannot be looser than the one the play qualified under. Without it a
        # play could fail the new gate in evaluate(), and a later pass whose price drifted into the
        # 2c band could still submit - which is the stacking this change exists to stop.
        if abs(float(ln) - float(rv["line"])) > 1e-9 and _tc:
            cv0 = lvcalc.convert((rv.get("al") or {}).get("sport"), mtype, rv.get("side"), rv["line"],
                                 rv["alert_af"], ln, am_q, book, 0, cents_worse,
                                 lvcalc.Reference(**rv["lv_ref"]) if rv.get("lv_ref") else None, CAP_LINE)
            if cv0["status"] != "ok":
                return False, f"{book}: line conversion unsupported without tolerance at order time - fail closed", None
            if american_to_prob(am_q) > cv0["max_prob"] + 1e-9:
                return False, (f"{book} at {fmt_line(mtype, ln)} is worse than the alert's line-adjusted value "
                               f"before the {PX_TOL_CENTS}c allowance - tolerance may not reverse that (fail closed)"), None
        c_eq_q = american_to_prob(am_q) - lv_credit(cv, rv["alert_cost"], tol)
    else:
        c_eq_q = american_to_prob(am_q) - hb * (rv.get("hp") or 0.0)
    try:   # Nov 12 SHADOW: records only; a failure to record can never change the verdict below
        lvsh.note_recheck(rv, book, ln, am, hb, c_eq_q, c_eq_q <= rv["alert_cost"] + tol + 1e-9)
    except Exception:
        pass
    if c_eq_q > rv["alert_cost"] + tol + 1e-9:
        # the worst acceptable RAW price at this line - the same number evaluate() stored as thr,
        # so the message can never again quote a bar from a different line than the price it refused
        allowed = (lv.get("px") or {}).get("thr")
        at_alert = lm.american(min(max(c_eq_q, 0.01), 0.99))
        return False, (f"{book} moved worse than the alert gate before the order "
                       f"(now {am_q:+d} at {fmt_line(mtype, ln)} = {at_alert:+d} at "
                       f"{fmt_line(mtype, rv['line'])}"
                       + (f", allowed {allowed:+d}" if allowed is not None else "")
                       + ") - fail closed"), None
    if mtype in ("spread", "total") and am_q < CAP_LINE:
        return False, f"{book} is now below the {CAP_LINE} cap ({am_q:+d}) - fail closed", None
    thr = (lv.get("px") or {}).get("thr")
    avail = sum(d for a, d in levels(book, fresh, qual=True)
                if a is not None and thr is not None and a >= thr)
    if avail <= 0:
        return False, f"{book} has no depth at or better than the alert number at order time - fail closed", None
    short = (f"; depth ${avail:,.0f} short of ${stake:,.0f} - partial rules apply"
             if stake and avail < float(stake) else "")
    return True, f"re-read {book} at order time: {am:+d}, depth ${avail:,.0f}{short}", fresh


def px_limit(pxd, stake, slip=None):
    """(strike_id, limit price, stake) for a ProphetX fill-or-kill: walk the ladder best price first, only levels at
    or better than the alert-equivalent threshold, until the stake is covered. Stake shrinks to what's there.

    Nov 11 (Peter, "BEST PRICE FIRST, NOT MAXIMUM DOLLARS FILLED"): the walk now stops at the BEST
    AVAILABLE price. Before this it kept descending to worse levels purely to reach `stake`, set the
    order's limit to the worst level it reached, and sized every contract at that worst price - so the
    bot paid up to widen the fill, and the 2c tolerance behaved as a target rather than a ceiling
    (`thr` is built as alert_cost + tol, so nothing anchored the walk to what was actually on offer).
    `thr` stays the OUTER eligibility bound. Levels worse than the best qualifying one by more than
    `slip` are no longer taken to reach the unit; the stake shrinks to the best-priced depth and
    live_remainder() takes what is left to the next VENUE at its own threshold.

    The one exception is MIN_ORDER: a sub-minimum order is refused outright and the play is lost, so
    while the walk has not yet gathered MIN_ORDER it may still extend past the slip bound (Peter,
    Nov 11: guard kept). It never extends past `thr` or the -130 cap, which are unchanged."""
    thr = pxd.get("thr")
    if slip is None:
        slip = BEST_SLIP
    lv = sorted((x for x in pxd.get("buy") or [] if x.get("american_after_fee") is not None and thr is not None
                 and x["american_after_fee"] >= thr and x.get("strike_id")), key=lambda x: -x["american"])
    got, limit = 0.0, None
    best = american_to_prob(lv[0]["american_after_fee"]) if lv else None
    for x in lv:
        # price-first: a worse level is taken only while the fill is still short of MIN_ORDER
        if (best is not None and american_to_prob(x["american_after_fee"]) > best + slip + 1e-9
                and got >= MIN_ORDER - 0.01):
            break
        got += x.get("dollars") or 0
        limit = x["american"]
        if got >= stake:
            break
    if not lv:
        return None, None, 0.0
    return lv[0]["strike_id"], limit, round(min(stake, got), 2)


def _account_rows(rows, graded, ids, seen_oids, _intents, _confirmed):
    """The ledger-row accounting, lifted out of bot_orders() UNCHANGED so that both the Gmail
    registry and the private store feed the identical rules (Nov 11).

    Extracted rather than reimplemented on purpose: one copy of the daily-stop, board/R1 lane and
    dedupe arithmetic means the two stores cannot drift apart. Mutates ids, seen_oids, _intents,
    _confirmed, LIVEKEYS, BOARD, R1 and NONPX exactly as the inline loop did."""
    for row in rows:
        for is_rest, lo in ([(False, row.get("live_order") or {}), (True, row.get("live_rest") or {})]
                            + [(False, x or {}) for x in (row.get("live_more") or [])]):
            if lo.get("status") != "placed" or not lo.get("order_id"):
                continue
            oid = str(lo["order_id"])
            ids[oid] = lo.get("book") or "prophetx"
            if row.get("key"):
                # Nov 12 (Peter, money): BOTH forms. The row carries the placing lane's play_key
                # ("r1|NCAAF|..."), the guards test derive_key(p), which has no lane prefix, so
                # storing only the raw key let a lane repeat its OWN bet - three live orders on one
                # NCAAF under. Storing both means the exact check hits whichever form the caller has.
                LIVEKEYS.add(row["key"])
                LIVEKEYS.add(lane_strip(row["key"]))
            # Nov 11: ONE ORDER IS COUNTED ONCE. ids is a dict and BOARD["keys"] is a set, so
            # both already dedupe - but BOARD["risk"] and NONPX["today"] are running sums, so
            # the same order described in two 'Bets LIVE:' emails used to add its money twice.
            # That now happens by design (journal_order writes a row the moment an order is
            # placed, and the end-of-run ledger writes the same order again) and could already
            # happen when a catch-up pass re-sent a ledger. Identity is the ORDER ID: the money
            # below is accumulated on first sight only. Over-counting is the safe direction but
            # it is still wrong - it would silently shrink the $1,500 board limit and the daily
            # stop. ids and LIVEKEYS are set above, so dedupe never weakens duplicate blocking.
            # Nov 11: the money identity is the CLIENT ID when there is one, so the
            # write-ahead intent row and the confirmed row for the SAME order count once -
            # while ids above still carries the venue's real order_id, which is the only
            # field linking a ProphetX TRADE back to an order.
            cid = lo.get("client_id")
            if cid:   # resolved AFTER the loop: IMAP order is not chronological, so a
                # confirmed row may be read before its own intent row.
                # Nov 12: a VOIDED intent is RESOLVED, not open - its order was refused before
                # submission and never reached the venue. Routing it to _confirmed is what stops
                # _bot_orders_finish() latching live orders on an order that does not exist.
                _resolved = lo.get("intent") and not (lo.get("voided") or row.get("voided"))
                (_intents if _resolved else _confirmed)[str(cid)] = row
            if str(cid or oid) in seen_oids:
                continue
            seen_oids.add(str(cid or oid))
            # Oct 28: Kalshi / PM US / Novig dollars risked TODAY (ET) count as lost in the daily stop.
            #
            # Nov 29 (Peter, "happening again"): known defect A, now blocking production. A row with
            # no decided_utc fell into `d_et in (None, today)` and was charged to EVERY day. MEASURED:
            # 16 of 99 rows had none, all from Nov 13-17, and they put $3,225.61 against the $3,000
            # stop on Nov 29 - refusing Lane 1's Titans/Jaguars Under 48.5 - while the rows actually
            # dated that day held about a third of it. All 16 carry run_start_utc and alert_utc, so
            # the date was never unknown, only read from the one field that was empty.
            #
            # So the row is dated by the first timestamp it has. A row with NONE of them still counts
            # as today, exactly as before: unknown exposure is charged, never waved through. This
            # changes which day a dated row belongs to; it does not change the stop, a lane cap, or
            # the fail-closed treatment of a genuinely undatable row.
            d_et = None
            for _f in ("decided_utc", "run_start_utc", "alert_utc"):
                try:
                    d_et = datetime.fromisoformat(str(row.get(_f)).replace("Z", "+00:00")).astimezone(lm.ET).date()
                    break
                except Exception:
                    continue
            # BOARD v3 PILOT ACCOUNTING (Peter, 11 Nov). Same ledger pass, same ET day. The
            # ledger row already carries "source", so the board lane is separable without a
            # new registry. The PLAY COUNT is taken BEFORE the settled-win skip, because a
            # won play still used one of the 10 slots; the RISK figure is taken after, so a
            # settled win or push stops consuming the $1,500.
            if row.get("source") == "board" and d_et in (None, datetime.now(lm.ET).date()):
                if row.get("key"):
                    BOARD["keys"].add(row["key"])      # one intended bet = one play, so a
                    # retry, a top-up or a partial fill of the same key never counts twice
                if graded.get(row.get("key")) not in ("W", "P"):
                    fs_b = _acct_fill(lo)
                    BOARD["risk"] += (max(float(fs_b or 0), float(lo.get("asked_stake") or 0))
                                      if (is_rest or fs_b is None) else float(fs_b))
            if row.get("source") == "r1" and d_et in (None, datetime.now(lm.ET).date()):   # same rules as the board block above
                if row.get("key"):
                    R1["keys"].add(row["key"])
                if graded.get(row.get("key")) not in ("W", "P"):
                    fs_r = _acct_fill(lo)
                    R1["risk"] += (max(float(fs_r or 0), float(lo.get("asked_stake") or 0))
                                   if (is_rest or fs_r is None) else float(fs_r))
            if row.get("source") == "ncs" and d_et in (None, datetime.now(lm.ET).date()):   # same rules again
                if row.get("key"):
                    NCS["keys"].add(row["key"])
                if graded.get(row.get("key")) not in ("W", "P"):
                    fs_n = _acct_fill(lo)
                    NCS["risk"] += (max(float(fs_n or 0), float(lo.get("asked_stake") or 0))
                                    if (is_rest or fs_n is None) else float(fs_n))
            if row.get("source") == "12k" and d_et in (None, datetime.now(lm.ET).date()):   # same rules again
                _K = k12_state(k12_league(row.get("key") or ""))   # Dec 12: NHL rows count against NHL's own caps
                if row.get("key"):
                    # Dec 12 (Peter: "Why am I getting MISSED ALERT ..."): ONE key per play. These sets are COUNTED
                    # (len = plays today), so adding both "12k|NHL|x" and "NHL|x" made every play count twice: 3 NHL
                    # plays read as 6/6 and refused Washington, Toronto, Utah and Buffalo. LIVEKEYS keeps both forms
                    # (membership only); the cap counts the stripped form, the form lane_consume and the gates use.
                    _K["keys"].add(lane_strip(row["key"]))
                if graded.get(row.get("key")) not in ("W", "P"):
                    fs_a = _acct_fill(lo)
                    _K["risk"] += (max(float(fs_a or 0), float(lo.get("asked_stake") or 0))
                                    if (is_rest or fs_a is None) else float(fs_a))
            if row.get("source") == "bm1" and d_et in (None, datetime.now(lm.ET).date()):   # same rules again
                if row.get("key"):
                    BM1["keys"].add(lane_strip(row["key"]))   # Dec 12: one key per play - same double count as 12K above
                if graded.get(row.get("key")) not in ("W", "P"):
                    fs_b = _acct_fill(lo)
                    _amt_b = (max(float(fs_b or 0), float(lo.get("asked_stake") or 0))
                              if (is_rest or fs_b is None) else float(fs_b))
                    # Dec 6 (re-posts): an ENDED BM1 bid counts its read fill, exactly as the daily stop below counts
                    # it - otherwise every expired 10-minute bid would eat the $1,300 limit at its full ask.
                    BM1["risk"] += reconciled_amount(lo, _amt_b, is_rest)[0]
            if row.get("source") == "dogs" and d_et in (None, datetime.now(lm.ET).date()):   # same rules again
                if row.get("key"):
                    DOGS["keys"].add(row["key"])
                if graded.get(row.get("key")) not in ("W", "P"):
                    fs_d = _acct_fill(lo)
                    DOGS["risk"] += (max(float(fs_d or 0), float(lo.get("asked_stake") or 0))
                                     if (is_rest or fs_d is None) else float(fs_d))
            if graded.get(row.get("key")) in ("W", "P"):
                continue   # settled win/push: not a loss toward the daily stop
            if (lo.get("book") or "prophetx") != "prophetx" and d_et in (None, datetime.now(lm.ET).date()):
                fs = _acct_fill(lo)   # fill-or-kill: what filled (unknown = all asked); resting: all asked
                _amt = (max(float(fs or 0), float(lo.get("asked_stake") or 0)) if (is_rest or fs is None)
                        else float(fs))
                _use, _why = reconciled_amount(lo, _amt, is_rest)
                NONPX["today"] += _use
                VENUE["raw"] += _amt          # what the pre-Nov-18 calculation would have said
                if _use == 0.0 and _amt > 0:
                    VENUE["released"] += 1
                elif _use != _amt:
                    VENUE["adjusted"] += 1


LANE_STATE = {"board": "BOARD", "r1": "R1", "dogs": "DOGS", "ncs": "NCS", "12k": "K12", "bm1": "BM1"}   # "rules" has no lane cap


def _acct_fill(lo):
    """A leg's filled_stake, with an explicitly FAILED fill read reported as None (unknown).

    Nov 27 (Peter, fix 4). _account_rows and lane_leg_amount must apply ONE rule, or the run-start
    snapshot and the in-run tally disagree about the same order. Both read the fill through here: a
    0.0 sitting beside fills_read False is a failed read, not a read zero, and unknown exposure
    reserves everything asked. Defence in depth behind the null at the dispatch sites, so a leg that
    reaches the accounting in the raw shape is still never booked at zero."""
    lo = lo or {}
    fs = lo.get("filled_stake")
    if fs is not None and (lo.get("fills_read") is False or lo.get("fill_read") is False):
        return None
    return fs


def lane_leg_amount(lo, is_rest):
    """Dollars ONE placed leg consumes of its lane's daily capacity.

    The same arithmetic as _account_rows() uses on the ledger, deliberately duplicated nowhere else:
    a RESTING leg and a leg whose fill is UNKNOWN reserve the full ask, a known fill counts what
    filled. Peter, 22 Nov: "open resting orders reserve full potential exposure until verified
    terminal evidence releases it; unknown or unreconciled exposure fails closed."
    """
    lo = lo or {}
    if lo.get("status") != "placed":
        return 0.0
    fs = _acct_fill(lo)
    a = lm.num(lo.get("asked_stake"))
    f = lm.num(fs)
    if is_rest or fs is None:
        return max(f or 0.0, a or 0.0)
    return f or 0.0


def lane_consume(p, r):
    """Charge THIS PLAY's combined exposure to its lane, in-run, after its orders are placed.

    Nov 27 (Peter): "Fix in-run accumulation of daily exposure and unique plays... Multiple
    submissions in the same run must not exceed the daily risk cap or unique-play maximum. Count
    multiple legs on the same play as one unique play, while accounting for their combined exposure."

    MEASURED GAP: BOARD["risk"] += and BOARD["keys"].add appear ONLY inside _account_rows(), the
    run-start ledger read. Nothing updated them after a placement, so two plays in one pass were both
    measured by their lane gate against the SAME baseline. With a $2,000 cap, a $1,700 starting
    exposure and two $200 plays, each gate saw 1700+200 <= 2000 and allowed it; the day ended at
    $2,100. The play maximum had the same hole: at 9 of 10, two new plays each computed 10 <= 10.
    (The catch-up passes are separate processes - the workflow shell loops `python -u executor.py` -
    so module state starts fresh each pass and there is no cross-pass double count. Verified before
    writing this, because resetting state that is already fresh would have hidden the real gap.)

    ONE PLAY, COMBINED EXPOSURE: keys is a set and the play key is added once, so a take plus a
    remainder leg plus a resting bid on the same bet is ONE unique play - while every placed leg's
    dollars are summed into risk. That is Peter's 4 Nov rule ("one play counts once") and his 27 Nov
    one ("accounting for their combined exposure") at the same time.

    Filled, pending, partial and resting legs all consume: lane_leg_amount() reserves the full ask
    for a resting or unknown leg and the filled amount for a read fill. Returns dollars charged.
    """
    lv = (r or {}).get("live") or {}
    from registry import row_lane as _row_lane
    # TWO different keys, for two different jobs, and mixing them up double-counts a play:
    #   lane resolution uses the LANE-PREFIXED play_key, so row_lane can read the prefix as well as
    #     `source` and refuse when they disagree;
    #   the KEYS SET uses derive_key(p), with NO prefix - because that is the form _account_rows puts
    #     in BOARD["keys"] from the ledger (ledger_row stores key = derive_key(p)) and the form the
    #     gates are asked about (lk = derive_key(p) or p["play_key"]). Adding the prefixed key here
    #     would make the same bet TWO plays against the cap: "NCAAF|..." from the ledger on the next
    #     pass and "r1|NCAAF|..." from this one.
    lane = _row_lane({"key": (p or {}).get("play_key"), "source": (p or {}).get("source")})
    attr = LANE_STATE.get(lane)
    if not attr:
        return 0.0            # Lane 1 and any unresolved lane have no lane-specific capacity
    state = globals().get(attr)
    if lane == "12k":
        state = k12_state(k12_league(p))   # Dec 12: an NHL 12K play charges NHL's own caps
    if not isinstance(state, dict):
        return 0.0
    legs = [(False, lv.get("order")), (True, lv.get("rest"))]
    legs += [(False, x) for x in (lv.get("more") or [])]
    amt = round(sum(lane_leg_amount(lo, is_rest) for is_rest, lo in legs), 2)
    key = derive_key(p) or (p or {}).get("play_key")
    if amt <= 0 and not any((lo or {}).get("status") == "placed" for _ir, lo in legs):
        return 0.0            # nothing was placed: charge nothing, and do not consume a play slot
    if key:
        state.setdefault("keys", set()).add(key)
    state["risk"] = round(float(state.get("risk") or 0.0) + amt, 2)
    return amt


def bot_orders(M, days=4):
    """{order_id: book} the bot PLACED in the last few days, read from its own 'Bets LIVE:' emails' LEDGER rows.
    Gmail is the registry (nothing financial in the public repo). None if unreadable -> live refuses (fail closed).
    Oct 27 fix (found by the brake check): match the SUBJECT PREFIX exactly ('Bets LIVE:'), via IMAP SUBJECT + SINCE and
    a header re-check, so dry-run emails (whose body says 'WOULD GO LIVE') are never read as live ones."""
    NONPX["today"] = 0.0
    NONPX_SHADOW.update(today=0.0, released=0, undated_kept=0, undated_amt_legs=0)
    VENUE.update(released=0, adjusted=0, raw=0.0)
    VENUE["idx"], VENUE["why"] = nvr.load_venue()
    # Nov 1 (Peter, "1a"): a non-ProphetX bot bet whose game is already graded in the feed no longer counts as lost:
    # a WIN or PUSH frees its money for the daily stop, a LOSS counts in full, ungraded still counts in full (safe side).
    graded = {}
    try:
        for e in load_feed():
            k = derive_key(e)
            if k and e.get("result") in ("W", "L", "P"):
                graded[k] = e["result"]
    except Exception:
        graded = {}
    try:
        ids, seen_oids = {}, set()   # seen_oids: one order's money is counted once (Nov 11)
        _intents, _confirmed = {}, {}   # write-ahead intents vs confirmed orders, by client_id
        all_rows = []
        # ---- Nov 11 (Peter, "b2"): the private store, when it is KNOWN COMPLETE for this window.
        # Measured: this Gmail read is 81.4s (~200 serial full-message IMAP fetches); one contents
        # GET of the store is ~0.25s. The switch is registry.complete_through(): until a backfill
        # proves the store holds every row Gmail holds for the window, Gmail is read instead, because
        # a store missing history would UNDERCOUNT exposure - fail-open on the one guard that caps a
        # losing day. Any failed write to the store clears that marker, so a dropped write sends the
        # next run back to the slow, complete path on its own.
        cut = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
        # Nov 12: the completeness marker is always tested against registry.KEEP_DAYS, so only a
        # caller that actually covers that window may assert or refresh it. See the backfill below.
        full_window = days >= registry.KEEP_DAYS
        rdata = None
        if registry.enabled():
            try:
                with perf("registry read (private store)"):
                    if registry.is_complete(cut):
                        rdata = registry.load()
            except Exception:
                rdata = None
        if rdata is not None:
            store_rows = rdata.get("orders") or []
            LEDGER_ROWS[:] = store_rows
            _account_rows(store_rows, graded, ids, seen_oids, _intents, _confirmed)
            # re-assert completeness so the claim cannot outlive the ability to write it: a run that
            # cannot refresh the stamp lets it go stale, and the next run returns to Gmail by itself.
            # Only the full-window caller may do this. The executor writes every order it places into
            # the store, so its re-assertion is backed by it being the authority for the window; a
            # short-window READER (signal_alerts, days=2) has verified nothing - refreshing the stamp
            # from it would extend a claim's life without re-confirming it, which is the one thing
            # the 12-minute freshness bound exists to prevent.
            if full_window:
                try:
                    registry.set_complete_through(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
                except Exception:
                    pass
            return _bot_orders_finish(M, ids, _intents, _confirmed, from_store=True)
        # ---- otherwise Gmail, which is always complete, and backfill the store from it.
        # Nov 12 (Peter, GO on the revert): the gmail_authoritative() guard that stood here is
        # removed with the email suppression that required it. It returned False when the store was
        # merely UNREADABLE, which made any registry outage stop live betting outright - and with
        # every durable row emailed again, Gmail genuinely is complete, so the guard protected
        # against a condition that no longer exists while creating one that did.
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
        with perf("registry read (Gmail IMAP)"):
            typ, data = M.uid("SEARCH", None, "SUBJECT", '"Bets LIVE:"', "SINCE", since)
        if typ != "OK":
            return None
        # Nov 12 (Peter, item 6): the bracket above wraps the SEARCH ONLY. This per-uid FETCH loop
        # was outside every perf bracket, which is why live_guards measured 581.7s while the two
        # brackets inside it read 2.6s and 0.2s - and why I twice explained that 581.7s with the
        # IMAP connection. A counter that does not cover the work cannot exonerate it. The whole
        # fetch is now one bracket with the email count, so the next slow run says where it went.
        _uids = (data[0].split() if data and data[0] else [])
        with perf("registry fetch (Gmail, full RFC822 per email)", n=len(_uids)):
          for uid in _uids:
            typ, d = M.uid("FETCH", uid, "(RFC822)")
            if typ != "OK" or not d or not d[0]:
                return None
            raw = d[0][1]
            subj = str(email.header.make_header(email.header.decode_header(email.message_from_bytes(raw).get("Subject") or "")))
            if not subj.startswith("Bets LIVE:"):
                continue   # IMAP SUBJECT is a substring match; only the executor's own live run emails count
            txt = body_text(raw)
            i = txt.rfind("LEDGER (machine-readable")
            if i < 0:
                return None   # a live email without its ledger: can't trust the registry
            TOKENS_SEEN.update(TOKRE.findall(txt))   # free: this text is already in hand
            rows, _ = json.JSONDecoder().raw_decode(txt[txt.index("[", i):])
            all_rows.extend(rows)
            _account_rows(rows, graded, ids, seen_oids, _intents, _confirmed)
        # BACKFILL: Gmail was complete for this window, so copying its rows in makes the store
        # complete too - and only then is the marker set. Both must succeed; if either fails the
        # marker is left unset and the next run simply reads Gmail again.
        #
        # Nov 12: the marker means "complete for registry.KEEP_DAYS", which is what is_complete()
        # tests it against - NOT "complete for this caller's window". A caller reading a SHORTER
        # window (signal_alerts passes days=2) scanned only part of that window, so asserting the
        # marker from it would let the next 4-day reader trust a store missing days 3-4 and
        # UNDERCOUNT exposure against the daily stop. Rows and tokens are upserts and always safe
        # to write; only the claim is withheld. Reading a short window stays safe for the opposite
        # reason: its cut is nearer, so a valid 4-day claim satisfies it and the reader gets a
        # superset of its own window.
        full_window = days >= registry.KEEP_DAYS
        if registry.enabled():
            try:
                with perf("registry backfill (private store)"):
                    if registry.put_rows(all_rows) and registry.put_tokens(TOKENS_SEEN):
                        if full_window:
                            registry.set_complete_through(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
                            registry.set_tokens_complete()   # the same emails carried both
                        else:
                            LOG.append(f"registry rows stored but completeness NOT asserted: "
                                       f"scanned {days}d < KEEP_DAYS {registry.KEEP_DAYS}")
                    else:
                        registry.invalidate()
                        registry.invalidate_tokens()
            except Exception as ex:
                LOG.append(f"registry backfill failed: {str(ex)[:60]}")
        LEDGER_ROWS[:] = all_rows
        return _bot_orders_finish(M, ids, _intents, _confirmed)
    except Exception:
        return None


def _bot_orders_finish(M, ids, _intents, _confirmed, from_store=False):
    """Shared tail of bot_orders(): unresolved write-ahead intents, then the result.

    Nov 11: an intent with no confirmed order means an order MAY exist at the venue and the bot
    cannot tell (ProphetX trades carry no external_id). Attribution is uncertain, so live_guards()
    refuses every further live order until Peter clears it with an email whose SUBJECT begins
    "INTENT CLEARED <client_id>", after checking My Trades. Subject-only and manual: the bot never
    emits that subject, so it cannot clear its own intent. Unchanged by the store migration - the
    clearance is Peter's email either way."""
    INTENT["open"] = {}
    for k, row in _intents.items():
        if k in _confirmed:
            continue
        if (row.get("voided") or ((row.get("live_order") or {}).get("voided"))):
            continue       # Nov 12: refused before submission, never transmitted - nothing to reconcile
        try:
            if intent_cleared(M, k):
                continue   # Peter's distinct, manual, subject-only authorization
        except Exception:
            pass           # cannot confirm it was cleared -> keep refusing (fail closed)
        if not from_store:
            # Nov 12: the bot's own VOID, for a run that read the MAILBOX. Skipped entirely on the
            # store path, where a voided row already carries voided=True and _account_rows() has
            # routed it to _confirmed - so looking it up again would be a Gmail round trip that
            # answers a question already answered. Muse's test_registry_migration pins that: the
            # fast path must read NO mail while still latching an unresolved intent open.
            # Same sender restriction as intent_cleared: the \\Sent label cannot be forged inbound.
            try:
                if subject_hits(M, k, INTENT_VOID_PREFIX, senders=authorized_senders()):
                    continue
            except Exception:
                pass       # cannot confirm the void -> keep refusing (fail closed)
        INTENT["open"][k] = row
    BOARD["known"] = True   # the ledger parsed, so today's board exposure above is real
    R1["known"] = True      # ...and today's R1 exposure
    NCS["known"] = True     # ...and today's NCS exposure
    DOGS["known"] = True    # ...and today's DOGS exposure
    K12["known"] = True    # ...and today's 12K exposure
    K12N["known"] = True   # ...NHL's too (Dec 12), read from the same rows
    BM1["known"] = True    # ...and today's BM1 exposure
    return ids


def _h(x):
    return hashlib.sha1(str(x).encode()).hexdigest()[:12]


GUARD = {"ok": None, "why": ""}
NONPX = {"today": 0.0}   # Oct 28: bot dollars risked today on books other than ProphetX (from the ledger registry)
# Nov 18 (Peter, approved; NOT ACTIVE). The corrected exposure runs BESIDE the live number and is read
# by nothing - live_guards still gates on NONPX["today"]. Two defects were investigated:
#   A. a row whose decided_utc is missing falls into the `d_et in (None, today)` branch and is charged
#      to EVERY day's stop, permanently. 16 of 67 registry rows are undated.
#   B. a resting bid keeps its full asked stake forever; nothing releases it when the bid comes off
#      the book unfilled.
# Only B is correctable here. A cannot be fixed by dating the row from expires_utc or the game start -
# Peter ruled that out explicitly, and rightly: neither is evidence of when the order was DECIDED. An
# undated row is released only when B's terminal test proves it dead, so genuine prior-day outstanding
# exposure is preserved. The rest need an independent fill reconciliation, not a date heuristic.
NONPX_SHADOW = {"today": 0.0, "released": 0, "undated_kept": 0, "undated_amt_legs": 0}
# Nov 18 (Peter: "Fix and activate the daily risk calculation"). ACTIVE. The venue index for the run,
# loaded once in bot_orders(); (None, None) means NO EVIDENCE and every leg keeps the registry's own
# figure. A read failure must never release a dollar.
# "why" starts as NOT ATTEMPTED and is overwritten the moment bot_orders() tries to load. That
# distinction matters in the log: a pass with no live play never evaluates the risk gate at all, and
# reading that as a failed load - or a failed load as "nothing to do" - is exactly the no-op that
# looks like success. A real failure reports its own reason from load_venue().
VENUE = {"idx": (None, None), "why": "NOT ATTEMPTED (no risk-gate evaluation this run)",
         "released": 0, "adjusted": 0, "raw": 0.0}


def reconciled_amount(lo, amt, is_rest):
    """(dollars to count, reason). The five rules, applied to one leg.

    1 filled    -> the ACTUAL filled amount from the venue, not the ask
    2 open      -> the whole outstanding commitment
    3 confirmed cancelled / rejected / expired with ZERO fills -> nothing
    4 unknown   -> the registry's own figure, unchanged
    5 settled   -> untouched here; the grading skip above already removes wins and pushes

    Unknown includes every failure mode: no venue index, no record for this leg, a status that is not
    conclusive, or any exception. Those all return `amt`, so the gate can only ever be as strict as
    it was before - which is the one direction a risk gate may fail in.
    """
    try:
        book = (lo.get("book") or "").strip().lower()
        if book in ("novig", "novig.us"):
            by, fb = VENUE["idx"]
            if by is None:
                return amt, "no venue evidence"
            cls, ev = nvr.classify(dict(lo, resting=is_rest), by, fb)
            if cls == nvr.UNKNOWN:
                return amt, "unknown at the venue"
            got = float(nvr.exposure_for(dict(lo, resting=is_rest), cls, ev))
            return (got if got <= amt else amt), cls          # never ABOVE the old figure
        if exposure_terminal(lo):
            return 0.0, "expired with an explicit zero fill"
        return amt, "registry figure"
    except Exception as ex:
        return amt, f"reconciliation failed ({str(ex)[:30]})"


def exposure_terminal(lo):
    """True only when this leg is PROVABLY off the book having filled NOTHING.

    Deliberately strict (Peter: "release ONLY when terminal status and zero fills are authoritatively
    confirmed"): an expiry in the past is not enough on its own, because an expired order may have
    filled before it expired. It requires an EXPLICIT zero from a venue read.

    filled_stake None means UNKNOWN, never zero - that distinction is the whole point. Five Novig
    resting bids carry None today and stay counted until something reconciles them; treating unknown
    as zero would release money that may be at a venue, which is the one direction a risk gate must
    never fail in.
    """
    e = lo.get("expires_utc")
    if not e:
        return False
    try:
        if datetime.fromisoformat(str(e).replace("Z", "+00:00")) >= datetime.now(timezone.utc):
            return False                       # still open: a live commitment
    except Exception:
        return False                           # unparseable expiry -> never released
    fs = lo.get("filled_stake")
    return isinstance(fs, (int, float)) and not isinstance(fs, bool) and float(fs) == 0.0

# ---------------------------------------------------------------- Board v3 pilot limits (Peter, 11 Nov)
# Lane-specific and ADDITIONAL to the global stop, which is untouched: px_live.preflight() still runs
# first and still refuses on the aggregate $2,250. These limits can only ever REFUSE a board order.
BOARD_DAILY_RISK = float(os.environ.get("EXEC_BOARD_DAILY_RISK", "") or "2000")   # Nov 11 (Peter): 1500 -> 2000
BOARD_MAX_PLAYS = int(os.environ.get("EXEC_BOARD_MAX_PLAYS", "") or "10")   # was 5 on the board; 10 for the pilot
# DAY BOUNDARY: America/New_York (lm.ET), the same boundary the global daily stop uses. A play is
# counted on the ET date of its decided_utc, so a 1 AM ET order belongs to that ET day, not UTC's.
BOARD = {"risk": 0.0, "keys": set(), "known": False}


def board_gate(risk, key=None):
    """(ok, why) for ONE board v3 order of `risk` dollars. Fail closed.

    Enforced HERE, in the executor, not on the board page - the board only tags calls, it cannot
    know what was submitted or is resting. Counts submitted AND resting orders; a retry, top-up or
    partial fill of the same intended bet shares its key and never counts as an extra play.

    The 10-play cap CANNOT override the risk limit: both are checked, and either one refuses."""
    if not BOARD["known"]:
        # The board ledger was not readable this run, so today's board exposure is unknown. An
        # unknown exposure can never be allowed to place money - same rule as the global registry.
        return False, "board exposure unknown this run (ledger unreadable) - fail closed"
    n = len(BOARD["keys"]) + (0 if (key and key in BOARD["keys"]) else 1)
    if n > BOARD_MAX_PLAYS:
        return False, (f"board play cap: {len(BOARD['keys'])} already submitted or resting today (ET), "
                       f"cap {BOARD_MAX_PLAYS}")
    try:
        risk = float(risk or 0)
    except Exception:
        return False, "board order risk unreadable - fail closed"
    if risk <= 0:
        return False, "board order risk is zero - fail closed"
    if BOARD["risk"] + risk > BOARD_DAILY_RISK + 1e-9:
        return False, (f"board daily risk limit: ${BOARD['risk']:,.2f} already at risk today (ET) + "
                       f"${risk:,.2f} would exceed ${BOARD_DAILY_RISK:,.0f}")
    return True, (f"ok (board today: {len(BOARD['keys'])}/{BOARD_MAX_PLAYS} plays, "
                  f"${BOARD['risk']:,.2f}/${BOARD_DAILY_RISK:,.0f} at risk)")


def r1_gate(risk, key=None):
    """(ok, why) for ONE R1 order of `risk` dollars. Fail closed. Mirrors board_gate: counts submitted AND resting
    orders; a retry, top-up or partial fill of the same key never counts as an extra play. The play cap cannot
    override the risk limit, and neither overrides the global daily stop."""
    if not R1["known"]:
        return False, "R1 exposure unknown this run (ledger unreadable) - fail closed"
    n = len(R1["keys"]) + (0 if (key and key in R1["keys"]) else 1)
    if n > R1_MAX_PLAYS:
        return False, f"R1 play cap: {len(R1['keys'])} already submitted or resting today (ET), cap {R1_MAX_PLAYS}"
    try:
        risk = float(risk or 0)
    except Exception:
        return False, "R1 order risk unreadable - fail closed"
    if risk <= 0:
        return False, "R1 order risk is zero - fail closed"
    if R1["risk"] + risk > R1_DAILY_RISK + 1e-9:
        return False, (f"R1 daily risk limit: ${R1['risk']:,.2f} already at risk today (ET) + "
                       f"${risk:,.2f} would exceed ${R1_DAILY_RISK:,.0f}")
    return True, f"ok (R1 today: {len(R1['keys'])}/{R1_MAX_PLAYS} plays, ${R1['risk']:,.2f}/${R1_DAILY_RISK:,.0f} at risk)"


def take_tol_cents(p, b):
    """Cents a taker fill may sit worse than the play's after-fee number. Dec 9: a 12K play priced at Pinnacle fair
    takes NOTHING worse than fair (Peter: "Pinnacle fair or better"); DOGS 2c on every book; otherwise 2c on
    ProphetX / Novig only."""
    if isinstance(p, dict) and p.get("k12_v2"):   # Dec 11: 12K v2 TAKE leg - best price, at most 10c under fair
        # Dec 12 (Peter): take_then_rest takes at Pinnacle fair or better after fees - nothing worse
        return 0 if K12_V2_NFL_MODE == "take_then_rest" else K12_V2_TAKE_TOL_CENTS
    if isinstance(p, dict) and (p.get("k12_fair") or p.get("source") == "bm1"):   # Dec 10: BM1 too (Peter: "yes")
        return 0
    return DOGS_TOL_CENTS if dogs_strict(p) else (PX_TOL_CENTS if b in TOL_BOOKS else 0)


def dogs_strict(p):
    """True for a DOGS play. ONE test, so the no-tolerance / alert-line-only / no-Gmail rules cannot
    drift apart. NO-REST WAS REMOVED on Nov 27 (Peter): Dogs may rest when immediate execution is
    unavailable or a fill-or-kill returns empty - see rest_wanted(). The other three still hold, and
    this docstring is the record that only one of the four was lifted."""
    return isinstance(p, dict) and p.get("source") == "dogs"


def dogs_route(r):
    """Nov 23 (Peter): "Trigger venue first, then Novig." After trigger_first() the route is cut to those two, in that
    order. Each was already accepted on its own by evaluate() at the alert line and the alert price or better with no
    tolerance, so Novig is only ever present because it passed independently. No third venue; none left = no order."""
    lcs = list(r.get("lcs") or [])
    trig = (r.get("route") or {}).get("trigger")
    keep = [c for c in lcs if c.get("book") == trig] + [c for c in lcs if c.get("book") == "novig" and c.get("book") != trig]
    r["lcs"], r["lc"] = keep, (keep[0] if keep else None)
    r["route"] = dict(r.get("route") or {}, dogs="trigger venue then Novig only", order=[c["book"] for c in keep])
    return r


def dogs_store_ok():
    """True only when the private token store can answer dedupe and side-taken with NO Gmail search."""
    try:
        return bool(registry.enabled() and registry.tokens_complete())
    except Exception:
        return False


def dogs_no_gmail(cands, where):
    """Nov 23 (Peter: "Confirm Dogs candidates cannot trigger Gmail reads"). handled_pids() and taken() answer from the
    private store when it is known complete and otherwise fall back to a Gmail search over every candidate's tokens.
    A DOGS candidate is therefore only admitted when the store can answer; otherwise it is dropped from THIS run, with
    a logged reason, before any search is built. Other lanes are returned untouched."""
    cands = list(cands or [])
    n = sum(1 for p in cands if dogs_strict(p))
    if not n or dogs_store_ok():
        return cands
    LOG.append(f"DOGS: {n} candidate(s) skipped this run at the {where} - the private store cannot answer, and DOGS "
               f"never uses the Gmail fallback")
    for p in cands:   # Dec 7 (Peter): held back, not lost - kept on file and retried the moment the store answers
        if dogs_strict(p) and p.get("play_key"):
            DOGS_HELD.setdefault(p["play_key"], p)
    return [p for p in cands if not dogs_strict(p)]


# ---------------------------------------------------------------- Dec 7 (Peter): no more silent DOGS misses
# "My number one priority is capturing valid Dogs triggers and executing without unnecessary delay." Night of Dec 6
# DOGS skipped Pacers ML +104 and Raptors -6.5 +108 because the duplicate-check record could not answer from 6:59 PM
# to 11:25 PM ET (registry.claims_health() has the cause). Three parts, none of which loosens a guard:
#   1. KEEPER - after every run (never before a trigger is handled) the record is rebuilt from the same Gmail ledger
#      that has always been the authority: at once when either claim has lapsed, daily in the quiet hours, and on
#      any run when a claim's window is down to its last day. The 4-day cliff can no longer be reached.
#   2. HELD TRIGGERS - a DOGS trigger the store cannot clear is kept on file (registry dogs_pending) instead of being
#      dropped. When the store answers again it re-enters as an ordinary DOGS candidate with the attempt time it lost
#      to the outage given back (the lane's 30 minutes of live attempts, counted only while the store was up). Every
#      normal guard still decides it: dedupe, other-side conflict, manual holds, the kill bar, the $ limits, and the
#      alert-number-or-better price rule.
#   3. RECHECK - a run whose keeper brings the store back while triggers are held asks the workflow for one more
#      pass at once (EXEC_RECHECK_FILE), so a held trigger is retried seconds after recovery, not at the next tick.
# A held trigger that ends without an order gets ONE ntfy notice (never Telegram, which stays live plays only) with
# the reason and how long the outage lasted.
DOGS_HELD = {}          # play_key -> play, held back THIS run because the store could not answer
DOGS_PENDING_IN = {}    # play_key -> record, held triggers re-entered as candidates THIS run
DOGS_PENDING_GONE = {}  # play_key -> (record, reason), held triggers out of time - notify once and drop
RUN = {"results": None, "keeper": None, "now": None}
KEEPER_QUIET_UTC = (8, 16)        # 3:00-10:59 AM ET: the daily renewal runs here, never at tip-off
KEEPER_RENEW_RETRY_MIN = 30       # a failed QUIET renewal is retried every 30 min; a lapsed claim is retried every run
DOGS_HELD_REASON = "the duplicate-check record could not answer"


def keeper_need(h, now):
    """None, or why the record should be rebuilt NOW. h = registry.claims_health()."""
    if not h:
        return None                          # store unreadable: nothing can be written either
    t, o = h["tokens"], h["orders"]
    if not t["valid"] or not o["valid"]:
        return "recover"                     # lapsed (4-day window, a 12-min GitHub gap, an invalidation)
    if min(t["days_left"], o["days_left"]) <= 1:
        return "expiring"                    # backstop if the quiet-hours renewal kept failing
    if KEEPER_QUIET_UTC[0] <= now.hour < KEEPER_QUIET_UTC[1] and min(t["through"], o["through"]) < now.strftime("%Y-%m-%d"):
        last = iso_t(h.get("keeper_try_at"))
        if not last or now - last >= timedelta(minutes=KEEPER_RENEW_RETRY_MIN):
            return "renew"
    return None


def gmail_backfill(M, days=None, now=None):
    """Rebuild the private store from the 'Bets LIVE:' ledger emails - the same read bot_orders() does on its
    Gmail path - and assert completeness only if nothing invalidated the store meanwhile. Counts only.
    Returns {"ok", "why", "emails", "rows", "tokens", "rows_only_in_gmail", "tokens_only_in_gmail"}."""
    days = days or registry.KEEP_DAYS
    now = now or datetime.now(timezone.utc)
    started = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {"ok": False, "why": "", "emails": 0, "rows": 0, "tokens": 0, "rows_only_in_gmail": 0, "tokens_only_in_gmail": 0}
    since = (now - timedelta(days=days)).strftime("%d-%b-%Y")
    typ, data = M.uid("SEARCH", None, "SUBJECT", '"Bets LIVE:"', "SINCE", since)
    if typ != "OK":
        out["why"] = "Gmail search failed"
        return out
    rows, toks = [], set()
    uids = data[0].split() if data and data[0] else []
    raws = []
    # ONE FETCH per 50 emails instead of one per email: the real rebuild fetched 169-178 emails one round trip at a
    # time (36-99 s). Fails closed if Gmail returns fewer messages than were asked for.
    for i in range(0, len(uids), 50):
        chunk = uids[i:i + 50]
        typ, d = M.uid("FETCH", b",".join(chunk), "(RFC822)")
        got = [x[1] for x in (d or []) if isinstance(x, tuple) and len(x) > 1 and x[1]]
        if typ != "OK" or len(got) != len(chunk):
            out["why"] = "Gmail fetch failed or incomplete"
            return out
        raws.extend(got)
    for raw in raws:
        subj = str(email.header.make_header(email.header.decode_header(email.message_from_bytes(raw).get("Subject") or "")))
        if not subj.startswith("Bets LIVE:"):
            continue
        txt = body_text(raw)
        i = txt.rfind("LEDGER (machine-readable")
        if i < 0:
            out["why"] = "a live email without its ledger"
            return out
        toks.update(TOKRE.findall(txt))
        got, _ = json.JSONDecoder().raw_decode(txt[txt.index("[", i):])
        rows.extend(got)
        out["emails"] += 1
    out["rows"], out["tokens"] = len(rows), len(toks)
    try:   # evidence for retiring Gmail: what the ledger held that the store did not (counts only)
        d0 = registry.load() or {}
        have_c = {str(o.get("_rid") or registry._rid(o)) for o in d0.get("orders") or [] if (o.get("_rid") or registry._rid(o))}
        out["rows_only_in_gmail"] = len({str(registry._rid(r)) for r in rows if registry._rid(r)} - have_c)
        out["tokens_only_in_gmail"] = len(toks - set((d0.get("handled") or {}).keys()))
    except Exception:
        pass
    if not (registry.put_rows(rows) and registry.put_tokens(toks)):
        registry.invalidate()
        registry.invalidate_tokens()
        out["why"] = "store write failed"
        return out
    if not registry.assert_complete_since(started):
        out["why"] = "the store was invalidated during the rebuild - not asserted, next run retries"
        return out
    out["ok"] = True
    return out


def keeper(now=None, imap_factory=None):
    """Rebuild the record if keeper_need() says so. Returns None (nothing needed) or the gmail_backfill() result."""
    now = now or datetime.now(timezone.utc)
    if not registry.enabled():
        return None
    need = keeper_need(registry.claims_health(now), now)
    if not need:
        return None
    try:
        registry.keeper_mark_try(now)
    except Exception:
        pass
    M = (imap_factory or _LazyIMAP)()
    try:
        res = gmail_backfill(M, now=now)
    except Exception as ex:
        res = {"ok": False, "why": f"{type(ex).__name__}"}
    finally:
        try:
            M.close()
        except Exception:
            pass
    res["need"] = need
    return res


def _et(t):
    try:
        return (t - timedelta(hours=5)).strftime("%-I:%M %p ET")
    except Exception:
        return "?"


def _held_used_min(rec, now):
    """Attempt-minutes this held trigger has already had while the store was answering."""
    used = float(rec.get("used_min") or 0.0)
    res = iso_t(rec.get("resume_utc"))
    if res:
        used += max(0.0, (now - res).total_seconds() / 60.0)
    return used


def dogs_pending_plays(now, have):
    """Held DOGS triggers that may be tried this run, as ordinary DOGS candidates. A held trigger is OUT of time once
    its game is inside the lane's lead time or its attempt minutes are spent; those are queued for one notice."""
    if not registry.enabled():
        return []
    pend = registry.dogs_pending()
    if not pend:
        return []
    store_ok = dogs_store_ok()
    out = []
    for k, rec in pend.items():
        p = dict(rec.get("play") or {})
        st = iso_t(p.get("start_utc"))
        if not st or not p.get("play_key"):
            DOGS_PENDING_GONE[k] = (rec, "record unreadable")
            continue
        if (st - now).total_seconds() / 60.0 < MIN_LEAD_MIN:
            DOGS_PENDING_GONE[k] = (rec, f"the game came inside {MIN_LEAD_MIN:.0f} min of start before the bot could act")
            continue
        if not store_ok:
            continue                       # still down: dogs_no_gmail() holds it again this run
        if _held_used_min(rec, now) >= DOGS_MAX_AGE_MIN:
            DOGS_PENDING_GONE[k] = (rec, f"no order in its {DOGS_MAX_AGE_MIN} min of attempts after the record came back")
            continue
        DOGS_PENDING_IN[k] = rec
        if k not in have:
            out.append(dict(p, dogs_held=True))
    if out:
        LOG.append(f"DOGS: {len(out)} held trigger(s) re-entered after the record came back")
    return out


def _r_placed(r):
    lv = (r or {}).get("live") or {}
    return any(((lv.get(f) or {}).get("status") == "placed") for f in ("order", "rest"))


def _held_notice(rec, reason, now):
    p = rec.get("play") or {}
    ent = p.get("dogs_entry") or {}
    a = iso_t(rec.get("first_skip_utc"))
    b = iso_t(rec.get("resume_utc")) or now
    mins = int(max(0, (b - a).total_seconds()) // 60) if a else 0
    am = ent.get("price_after_fee")
    price = (f"{int(am):+d}" if isinstance(am, (int, float)) else "?") + f" {ent.get('book_key') or ''}".rstrip()
    return ("DOGS MISSED - infrastructure",
            f"{p.get('bet')} ({p.get('game')})\nAlert: {price}\nOutage: {DOGS_HELD_REASON}, "
            f"{_et(a) if a else '?'} to {_et(b)} ({mins} min)\nNot placed: {reason}\n"
            f"The bot will not place it. Bet by hand only at the alert price or better.")


def dogs_pending_flush(now):
    """Persist this run's held triggers, give held ones their resume time, and close out the ones that ended.
    Returns (held_now, notices_sent)."""
    if not registry.enabled() or not (DOGS_HELD or DOGS_PENDING_IN or DOGS_PENDING_GONE):
        return 0, 0                          # nothing held, retried or ended this run: no store read
    pend = registry.dogs_pending()
    if pend is None:
        return 0, 0
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    up, drop, notices = {}, set(), []
    for k, p in DOGS_HELD.items():          # held THIS run (store down)
        rec = dict(pend.get(k) or {})
        if not rec:
            a = iso_t(p.get("alert_utc"))
            rec = {"play": {x: v for x, v in p.items() if x != "dogs_held"}, "first_skip_utc": stamp,
                   "used_min": round(max(0.0, (now - a).total_seconds() / 60.0), 2) if a else 0.0}
        elif rec.get("resume_utc"):         # the outage came back after a resume: bank the minutes it had
            rec["used_min"] = round(_held_used_min(rec, now), 2)
            rec["resume_utc"] = ""
        rec["last_skip_utc"] = stamp
        up[k] = rec
    by_key = {}
    for r in RUN.get("results") or []:
        pk = ((r or {}).get("play") or {}).get("play_key")
        if pk:
            by_key[pk] = r
    toks = None
    for k, rec in DOGS_PENDING_IN.items():  # re-entered this run (store up)
        if k in up:
            continue
        r = by_key.get(k)
        if r is not None and _r_placed(r):
            drop.add(k)                      # placed: the LIVE PLAY alert already said so
            continue
        if r is not None and r.get("verdict") != "HELD" and not order_retryable(r):
            drop.add(k)                      # decided without an order: one notice
            why = r.get("reason") or "; ".join(((r.get("live") or {}).get("why")) or []) or "not placed"
            notices.append(_held_notice(rec, why, now))
            continue
        if r is None:
            if toks is None:
                toks = registry.token_set()
            if pid(k) in toks:
                drop.add(k)                  # already decided by an earlier run
                continue
        if not rec.get("resume_utc"):
            up[k] = dict(rec, resume_utc=stamp)
    for k, (rec, why) in DOGS_PENDING_GONE.items():
        if k in up:
            continue
        drop.add(k)
        notices.append(_held_notice(rec, why, now))
    ok = registry.dogs_pending_update(upsert=up, drop=drop)
    sent = 0
    if ok:                                   # notify only once the record is closed, so a notice is never repeated
        for title, body in notices:
            try:
                sent += int(bool(push(title, body, mirror=False)))   # ntfy only: Telegram stays live plays only
            except Exception:
                pass
    return len(up), sent


def after_run():
    """End of every pass: rebuild the record if needed, then settle held DOGS triggers. Never raises."""
    now = datetime.now(timezone.utc)
    lines = []
    try:
        res = keeper(now)
        RUN["keeper"] = res
        if res is not None:
            lines.append(f"record keeper ({res.get('need')}): {'REBUILT' if res.get('ok') else 'FAILED - ' + str(res.get('why'))}"
                         f"; {res.get('emails', 0)} ledger emails, {res.get('rows_only_in_gmail', 0)} rows and "
                         f"{res.get('tokens_only_in_gmail', 0)} tokens were in Gmail but not the store")
    except Exception as ex:
        res = None
        lines.append(f"record keeper error: {type(ex).__name__}")
    try:
        held, sent = dogs_pending_flush(now)
        if held or sent or DOGS_PENDING_IN:
            lines.append(f"DOGS held triggers: {held} on file, {len(DOGS_PENDING_IN)} retried, {sent} missed notice(s)")
        if held and res and res.get("ok") and os.environ.get("EXEC_RECHECK_FILE"):
            with open(os.environ["EXEC_RECHECK_FILE"], "w") as fh:
                fh.write("recheck")
            lines.append("record back with DOGS triggers held: asking for an immediate recheck pass")
    except Exception as ex:
        lines.append(f"DOGS held-trigger step error: {type(ex).__name__}")
    try:
        lane_observe_results(RUN.get("results"))
        n = lane_health_step(now)
        if n:
            lines.append(f"lane health: {n} lane notice(s) sent (ntfy)")
    except Exception as ex:
        lines.append(f"lane health step error: {type(ex).__name__}")
    for ln in lines:
        print(ln)


# ---------------------------------------------------------------- Dec 7 (Peter: "It's been down a lot")
# The BOT BLOCKED alert (Nov 28) fires only when EVERY lane stops. A single lane could stop for days unseen: DOGS was
# refused for about a week (kill-bar grading could not read one order) and Peter found out late. So each live lane
# now has its own edge alert, on ntfy only (Telegram stays live plays only):
#   LANE BLOCKED   when a lane-wide fail-closed refusal has lasted LANE_BLOCK_ALERT_MIN minutes (a one-pass blip that
#                  clears on the recheck stays quiet), once per block;
#   LANE RECOVERED once, when evidence shows the lane can bet again (a play went live, or the failing check passed).
# Rule limits (play cap, daily risk, price, timing) are NOT outages and are never reported here. Every block, short or
# long, is kept with its start and end (registry lane_outages) for the weekly uptime line (lane_uptime.py).
# Alerting only: nothing here gates, delays or changes an order.
LANE_LABEL = {"rules": "Lane 1", "board": "Board", "dogs": "DOGS", "12k": "12K", "bm1": "BM1", "r1": "R1",
              "ncs": "NCS", "all": "ALL LANES"}
LANE_BLOCK_ALERT_MIN = 10
LANE_INFRA = (("exposure unknown this run", "exposure"), ("needs the shared unit ledger enforced", "unit_ledger"),
              ("DOGS kill bar", "kill_bar"))
LANE_OBS = {}   # lane -> {"ok": bool, "why", "cat"} seen THIS run


def lanes_live():
    on = (("rules", RULES_LIVE), ("board", BOARD_LIVE), ("dogs", DOGS_LIVE), ("12k", K12_LIVE), ("bm1", BM1_LIVE),
          ("r1", R1_LIVE), ("ncs", NCS_LIVE))
    return {k for k, v in on if v and px_live.LIVE and only_lane() in ("*", k)}


def lane_observe_results(results):
    """Lane-wide verdicts from this run's decisions: a play that went live proves its lane works; a lane-wide
    fail-closed refusal is a block. Everything else (rules, prices, caps) says nothing about the lane's health."""
    for r in results or []:
        lane = ((r or {}).get("play") or {}).get("source")
        lv = (r or {}).get("live") or {}
        if lane not in LANE_LABEL or not lv:
            continue
        if lv.get("go"):
            LANE_OBS.setdefault(lane, {"ok": True})
            continue
        for w in lv.get("why") or []:
            w = str(w)
            for pat, cat in LANE_INFRA:
                if pat in w and ("fail closed" in w or cat == "kill_bar"):
                    LANE_OBS[lane] = {"ok": False, "why": w[:200], "cat": cat}


def _lane_healthy(lane, cat):
    """True when THIS run proves the check behind a block now passes (no play needed)."""
    try:
        if cat == "store":
            return dogs_store_ok()
        if cat == "kill_bar":
            return not dogs_kill_state().get("blocked")
        if cat == "unit_ledger":
            return _unit_ledger_mode() == "on"
        if cat == "exposure":
            st = {"board": BOARD, "dogs": DOGS, "12k": K12, "bm1": BM1, "r1": R1, "ncs": NCS}.get(lane)
            return bool(st and st.get("known"))
        if cat == "guard":
            return not (registry.guard_block_state() or {}).get("key")
    except Exception:
        return False
    return False


def _dur(a, b):
    m = int(max(0, (b - a).total_seconds()) // 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


def lane_health_step(now):
    """Run once per pass, after the run's work. Opens, alerts and closes per-lane blocks. Returns notices sent."""
    if not registry.enabled():
        return 0
    live = lanes_live()
    if "dogs" in live:
        if DOGS_HELD:
            LANE_OBS["dogs"] = {"ok": False, "why": DOGS_HELD_REASON, "cat": "store"}
        try:
            ks = dogs_kill_state(now)
            if ks.get("blocked"):
                LANE_OBS["dogs"] = {"ok": False, "why": str(ks.get("why") or "DOGS kill bar")[:200], "cat": "kill_bar"}
        except Exception:
            pass
    blocks, _ = registry.lane_blocks()
    if blocks is None:
        return 0
    up, close, notes = {}, {}, []
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    try:   # every lane at once: the Nov 28 guard keeps its own immediate alert; recorded here for uptime only
        g = registry.guard_block_state() or {}
    except Exception:
        g = {}
    if g.get("key") and "all" not in blocks:
        up["all"] = {"since": g.get("since") or stamp, "why": str(g.get("key"))[:200], "cat": "guard", "alerted": True}
    elif not g.get("key") and "all" in blocks:
        close["all"] = blocks["all"]
    for lane in sorted(set(LANE_LABEL) - {"all"}):
        cur, obs = blocks.get(lane), LANE_OBS.get(lane)
        if lane not in live:
            if cur:
                close[lane] = cur          # switched off: an intentional stop, not an outage to report
            continue
        if obs and not obs["ok"]:
            up[lane] = dict(cur or {"since": stamp, "alerted": False}, why=obs["why"], cat=obs["cat"])
        elif cur and ((obs and obs["ok"]) or _lane_healthy(lane, cur.get("cat"))):
            close[lane] = cur
            if cur.get("alerted"):
                a = iso_t(cur.get("since")) or now
                notes.append((f"LANE RECOVERED: {LANE_LABEL[lane]}",
                              f"{LANE_LABEL[lane]} can bet again.\nBlocked {_et(a)} to {_et(now)} ({_dur(a, now)}).\n"
                              f"Why it was blocked: {cur.get('why')}"))
    for lane, b in list(up.items()) + [(k, v) for k, v in blocks.items() if k not in up and k not in close]:
        a = iso_t(b.get("since")) or now
        if not b.get("alerted") and lane != "all" and now - a >= timedelta(minutes=LANE_BLOCK_ALERT_MIN):
            up[lane] = dict(b, alerted=True)
            others = sorted(LANE_LABEL[x] for x in live if x != lane)
            notes.append((f"LANE BLOCKED: {LANE_LABEL[lane]}",
                          f"{LANE_LABEL[lane]} cannot place bets.\nWhy: {b.get('why')}\n"
                          f"Since {_et(a)} ({_dur(a, now)}).\n"
                          + (f"Still able to bet: {', '.join(others)}." if others else "")))
    if not registry.lane_blocks_update(upsert=up, close=close, now=now):
        return 0          # not recorded: say nothing, so the next run sends each notice exactly once
    sent = 0
    for title, body in notes:
        try:
            sent += int(bool(push(title, body, mirror=False)))   # ntfy only
        except Exception:
            pass
    return sent


# ---------------------------------------------------------------- DOGS kill bar (Peter, Nov 23) - ENFORCED
# Ruling: the pilot stops at -0.10u/play or worse once 30 verified live fills are graded. This is that rule in code;
# dogs_gate() asks it before every live DOGS order. It can only ever REFUSE.
#   fill      one DOGS order row (lane from the stored row, registry.row_lane) in the durable reporting ledger
#             (reporting/ledger.enc, append-only, never pruned - the 4-day registry cannot hold 30 fills)
#   verified  the venue fill was read back: filled_stake > 0 on the order, or a FILLED/PARTIAL fill record under its
#             order id / client id. An order sent but never read back is NOT verified.
#   graded    W/L/P from the liquidity feed for the same play key AND market (first bettable print, as the lane
#             selects). A spread and a moneyline on one team share a play key, so the market is part of the join.
#   units     flat, at the fill's after-fee price: win = am/100 (plus money) or 100/|am|, loss = -1, push = 0
# FAILS CLOSED when the grading data is not reliable: ledger or feed unreadable, ledger not refreshed for
# DOGS_KILL_STALE_H hours, a live DOGS order still unread or ungraded DOGS_KILL_OVERDUE_H hours after its game
# started, or a verified fill with no usable price. Any of those refuses live DOGS orders until it clears.
DOGS_KILL_N = 30
DOGS_KILL_BAR = -0.10
DOGS_KILL_STALE_H = 48.0
DOGS_KILL_OVERDUE_H = 72.0
DOGS_KILL = {"state": None}


def dogs_units(am, res):
    if res == "P":
        return 0.0
    if res == "L":
        return -1.0
    am = float(am)
    return am / 100.0 if am > 0 else 100.0 / abs(am)


def _dogs_same_side(a, b):
    """Dec 7: True when two play keys name the SAME game and the SAME side, however each source spells the teams
    ("Tennessee @ Vanderbilt" / "Tennessee Volunteers @ Vanderbilt Commodores", "at" / "@"). BOTH teams must match -
    one name's words all inside the other's - and the side must be the same team. Stricter than same_bet() on
    purpose: same_bet errs toward a match, which is safe for blocking a duplicate and wrong for reading a grade
    (it calls Jets @ Dolphins and Patriots at Dolphins the same bet)."""
    import re as _re

    def _parts(k):
        p = str(k or "").split("|")
        if len(p) < 4:
            return None
        g = _re.split(r"\s+(?:@|at|vs\.?)\s+", p[1].strip(), maxsplit=1, flags=_re.I)
        return (p[0].upper(), p[2], [g[0], g[1]] if len(g) == 2 else None, p[3]) if len(g) == 2 else None

    def _w(t):
        return set(_re.findall(r"[a-z0-9]+", str(t).lower()))

    def _same(x, y):
        wx, wy = _w(x), _w(y)
        return bool(wx and wy) and (wx <= wy or wy <= wx)
    pa, pb = _parts(a), _parts(b)
    if not pa or not pb or pa[0] != pb[0] or pa[1] != pb[1]:
        return False
    if not (_same(pa[2][0], pb[2][0]) and _same(pa[2][1], pb[2][1])):
        return False
    sa = 0 if _same(pa[3], pa[2][0]) else 1 if _same(pa[3], pa[2][1]) else None
    sb = 0 if _same(pb[3], pb[2][0]) else 1 if _same(pb[3], pb[2][1]) else None
    return sa is not None and sa == sb


def dogs_kill_eval(orders, fill_ids, results, now, ledger_seen=None, not_sent_ids=None):
    """Pure. orders = stored DOGS order rows; fill_ids = ids with a FILLED/PARTIAL fill record;
    results = {(key, market): W/L/P}; not_sent_ids = client ids the Novig runner itself recorded as refused BEFORE
    submission (nothing reached the venue, zero filled) - read back as a zero fill, exactly like filled_stake 0.
    Returns {"blocked", "why", "n", "units", "mean", "unverified", "overdue"}."""
    out = {"blocked": False, "why": "", "n": 0, "units": 0.0, "mean": None, "unverified": 0, "overdue": 0}

    def _stop(why):
        out.update(blocked=True, why=why)
        return out
    if ledger_seen is not None and now - ledger_seen > timedelta(hours=DOGS_KILL_STALE_H):
        return _stop(f"DOGS kill bar: grading ledger not refreshed for over {DOGS_KILL_STALE_H:.0f}h - fail closed")
    plays = {}
    for o in orders or []:
        if not isinstance(o, dict) or not o.get("live") or not o.get("key"):
            continue
        los = [x for x in [o.get("live_order")] + list(o.get("live_more") or []) if isinstance(x, dict)]
        sent = [x for x in los if x.get("status") == "placed"]
        if not sent:
            continue
        ver = [x for x in sent
               if (isinstance(x.get("filled_stake"), (int, float)) and not isinstance(x.get("filled_stake"), bool)
                   and float(x["filled_stake"]) > 0)
               or str(x.get("order_id") or "") in fill_ids or str(x.get("client_id") or "") in fill_ids]
        _ns = not_sent_ids or set()
        # a Novig leg's order_id IS the runner's client id (book_live.novig_place returns the same uuid for both),
        # while its client_id field holds the cloud's own id - so both are asked, as novig_writeback indexes them
        zero = all((isinstance(x.get("filled_stake"), (int, float)) and not isinstance(x.get("filled_stake"), bool)
                    and float(x["filled_stake"]) == 0)
                   or str(x.get("client_id") or "") in _ns
                   or (str(x.get("book") or "").strip().lower() in ("", "novig") and str(x.get("order_id") or "") in _ns)
                   for x in sent) and not ver
        if zero:
            continue   # read back and nothing filled: not a fill
        mk = "spread" if o.get("alert_line") is not None else "moneyline"   # ledger_row: alert_line = the spread, None on ML
        d = plays.setdefault((o["key"], mk), {"ver": False, "am": None, "start": None})
        d["ver"] = d["ver"] or bool(ver)
        am = o.get("live_px_price_after_fee")
        d["am"] = am if am is not None else d["am"]
        d["start"] = iso_t(o.get("start_utc")) or d["start"]
    late = timedelta(hours=DOGS_KILL_OVERDUE_H)

    def _graded(k):
        # Dec 7 (Peter: "fix asap"): the feed names a game its own way ("Tennessee @ Vanderbilt", "New York Jets at
        # Miami Dolphins") while the order carries the executor's key ("Tennessee Volunteers @ Vanderbilt Commodores",
        # "... @ ..."). The exact lookup missed both Nov 28-29 bets, called them ungraded, and the 72-hour rule then
        # stopped the lane from Dec 2 on - 31 selectable signals last week, zero bets. Same market, and the SAME BET by
        # the matcher duplicate blocking already trusts (it tells the two sides apart). Two different grades for one
        # bet is unreadable, not a guess: it stays ungraded and the lane stays closed.
        if k in results:
            return results[k]
        hits = {v for (rk, rm), v in results.items() if rm == k[1] and _dogs_same_side(k[0], rk)}
        return hits.pop() if len(hits) == 1 else None
    for k, d in plays.items():
        res = _graded(k)
        old = d["start"] is None or now - d["start"] > late
        if not d["ver"]:
            out["unverified"] += 1
            out["overdue"] += 1 if old else 0
            continue
        if res not in ("W", "L", "P"):
            out["overdue"] += 1 if old else 0
            continue
        try:
            u = dogs_units(d["am"], res)
        except (TypeError, ValueError, ZeroDivisionError):
            return _stop("DOGS kill bar: a verified fill has no usable fill price - fail closed")
        out["n"] += 1
        out["units"] += u
    out["units"] = round(out["units"], 4)
    out["mean"] = round(out["units"] / out["n"], 4) if out["n"] else None
    if out["overdue"]:
        return _stop(f"DOGS kill bar: {out['overdue']} live order(s) still unread or ungraded "
                     f"{DOGS_KILL_OVERDUE_H:.0f}h after the start - grading not reliable, fail closed")
    if out["n"] >= DOGS_KILL_N and out["mean"] <= DOGS_KILL_BAR + 1e-9:
        return _stop(f"DOGS KILL BAR HIT: {out['mean']:+.3f}u/play over {out['n']} verified live fills "
                     f"(bar {DOGS_KILL_BAR:+.2f} at {DOGS_KILL_N}) - lane stopped")
    out["why"] = (f"kill bar ok ({out['n']}/{DOGS_KILL_N} verified graded fills"
                  + (f", {out['mean']:+.3f}u/play" if out["n"] else "") + ")")
    return out


def dogs_feed_results():
    """{(play key, market): W/L/P} from the liquidity feed, on the first bettable print per game+market+side - the lane's own
    selection - so a grade is only ever read for the row the play was built from. Raises if the feed is unreadable."""
    with open(DOGS_FEED) as fh:
        a = json.load(fh)
    rows = a if isinstance(a, list) else (a.get("alerts") or [])
    elig = [x for x in rows if isinstance(x, dict) and not x.get("artifact") and not x.get("close_suspect")
            and str(x.get("book") or "").strip().lower() not in DOGS_NOT_BETTABLE and iso_t(x.get("alerted_utc"))]
    elig.sort(key=lambda x: iso_t(x.get("alerted_utc")))
    first, out = {}, {}
    for x in elig:
        first.setdefault((str(x.get("game")).lower(), x.get("market"), str(x.get("side")).lower()), x)
    for x in first.values():
        if x.get("result") not in ("W", "L", "P") or not dogs_qualifies(x):
            continue
        bet = dogs_bet(x)
        k = derive_key({"sport": x.get("league") or "", "game": x.get("game") or "", "bet": bet}) if bet else None
        if k:
            out.setdefault((k, x.get("market")), x["result"])
    return out


def novig_not_sent_ids():
    """Client ids the home Novig runner recorded as refused BEFORE submission - its own read-back says nothing was
    sent and nothing filled (status refused, fill_read true, fill_read_src "not submitted", filled_qty 0).

    Dec 7 (Peter: "Fix now"). DOGS was refused from Nov 30 noon ET on: the bot's Nov 27 Buffalo -7.5 order
    (0801d4d2) was stopped by the runner's hard limits and never sent - Peter's hand bet was the only one - but the
    grading ledger never got that read-back, so the kill bar counted it as an unread fill and failed closed for a
    week. Only this exact proof counts; anything else stays unread. An unreadable snapshot gives an empty set, so the
    kill bar fails closed exactly as before."""
    try:
        d, _why = registry.read_json("snapshot/novig_orders.json")
    except Exception:
        return set()
    out = set()
    for o in ((d or {}).get("orders") or []) if isinstance(d, dict) else []:
        if (isinstance(o, dict) and o.get("client_id") and str(o.get("status")) == "refused" and o.get("fill_read") is True
                and str(o.get("fill_read_src") or "") == "not submitted" and o.get("filled_qty") in (0, 0.0, "0")):
            out.add(str(o["client_id"]))
    return out


def dogs_kill_state(now=None):
    """The kill-bar verdict for this run, read once. Any failure to read is a refusal, never a pass."""
    if DOGS_KILL["state"] is not None:
        return DOGS_KILL["state"]
    now = now or datetime.now(timezone.utc)
    try:
        import reporting_ledger as _rl
        L = _rl.load_ledger()
        if not L.get("events"):
            raise RuntimeError("durable ledger empty or missing")
        cur = _rl.latest(L)
        seen = max((iso_t(e.get("seen_utc")) for e in L["events"] if iso_t(e.get("seen_utc"))), default=None)
        if seen is None:
            raise RuntimeError("durable ledger carries no timestamp")
        orders = [d for (kind, _i), (_f, d) in cur.items() if kind == "order" and registry.row_lane(d) == "dogs"]
        # a fill record is keyed by the VENUE order id; the cloud order row carries the CLIENT id (Novig), so both
        # ids of a filled record count - joining on the key alone would miss every Novig fill (Nov 23 root cause)
        fill_ids = {str(x) for (kind, i), (_f, d) in cur.items()
                    if kind == "fill" and (d or {}).get("state") in ("FILLED", "PARTIAL")
                    for x in (i, (d or {}).get("client_id")) if x}
        st = dogs_kill_eval(orders, fill_ids, dogs_feed_results(), now, seen, novig_not_sent_ids())
    except Exception as ex:
        st = {"blocked": True, "n": 0, "units": 0.0, "mean": None, "unverified": 0, "overdue": 0,
              "why": f"DOGS kill bar: grading data unreadable ({type(ex).__name__}) - fail closed"}
    DOGS_KILL["state"] = st
    LOG.append("DOGS " + ("REFUSED - " if st["blocked"] else "") + st["why"])   # counts and units only
    return st


def dogs_gate(risk, key=None):
    """(ok, why) for ONE DOGS order of `risk` dollars. Fail closed, exactly as board_gate, r1_gate and ncs_gate:
    unknown exposure (ledger unreadable), the play cap, an unreadable or zero risk, or the daily risk limit all refuse.
    Nov 23: the kill bar is asked first, and it refuses on a hit OR on grading data it cannot trust."""
    ks = dogs_kill_state()
    if ks.get("blocked"):
        return False, ks.get("why") or "DOGS kill bar unreadable - fail closed"
    # Nov 23 (Peter, condition 3): the home Novig runner only CLAIMS a play's one unit from the shared ledger when
    # EXEC_UNIT_LEDGER is "on" (in "record" it writes and refuses nothing). DOGS routes to Novig second, so a live
    # DOGS order requires the ledger ENFORCED - one budget, one play identity, across the cloud and the runner.
    if _unit_ledger_mode() != "on":
        return False, (f"DOGS needs the shared unit ledger enforced (EXEC_UNIT_LEDGER is '{_unit_ledger_mode()}', "
                       f"not 'on') - fail closed")
    if not DOGS["known"]:
        return False, "DOGS exposure unknown this run (ledger unreadable) - fail closed"
    n = len(DOGS["keys"]) + (0 if (key and key in DOGS["keys"]) else 1)
    if n > DOGS_MAX_PLAYS:
        return False, f"DOGS play cap: {len(DOGS['keys'])} already submitted or resting today (ET), cap {DOGS_MAX_PLAYS}"
    try:
        risk = float(risk)
    except (TypeError, ValueError):
        return False, "DOGS order risk unreadable - fail closed"
    if not (risk > 0):
        return False, "DOGS order risk is zero - fail closed"
    if DOGS["risk"] + risk > DOGS_DAILY_RISK + 1e-9:
        return False, (f"DOGS daily risk limit: ${DOGS['risk']:,.2f} already at risk today (ET) + "
                       f"${risk:,.2f} would exceed ${DOGS_DAILY_RISK:,.0f}")
    return True, f"ok (DOGS today: {len(DOGS['keys'])}/{DOGS_MAX_PLAYS} plays, ${DOGS['risk']:,.2f}/${DOGS_DAILY_RISK:,.0f} at risk)"


def ncs_gate(risk, key=None):
    """(ok, why) for ONE NCS order of `risk` dollars. Fail closed, exactly as board_gate and r1_gate:
    counts submitted AND resting orders, a retry or partial fill of the same key is never an extra
    play, the play cap cannot override the risk limit, and neither overrides the global daily stop.

    NCS_DAILY_RISK starts at half R1's ($1,000) because this lane has no forward record yet - its
    case rests on CLV (+1.34c vs the board close, beat close 62%), not on outcomes."""
    if not NCS["known"]:
        return False, "NCS exposure unknown this run (ledger unreadable) - fail closed"
    n = len(NCS["keys"]) + (0 if (key and key in NCS["keys"]) else 1)
    if n > NCS_MAX_PLAYS:
        return False, f"NCS play cap: {len(NCS['keys'])} already submitted or resting today (ET), cap {NCS_MAX_PLAYS}"
    try:
        risk = float(risk or 0)
    except Exception:
        return False, "NCS order risk unreadable - fail closed"
    if risk <= 0:
        return False, "NCS order risk is zero - fail closed"
    if NCS["risk"] + risk > NCS_DAILY_RISK + 1e-9:
        return False, (f"NCS daily risk limit: ${NCS['risk']:,.2f} already at risk today (ET) + "
                       f"${risk:,.2f} would exceed ${NCS_DAILY_RISK:,.0f}")
    return True, f"ok (NCS today: {len(NCS['keys'])}/{NCS_MAX_PLAYS} plays, ${NCS['risk']:,.2f}/${NCS_DAILY_RISK:,.0f} at risk)"


def live_guards():
    """Once per run, before any live order (Oct 27): load the bot-order registry so the $3,000 global daily stop counts only
    the bot's own orders, not Peter's manual bets. Unreadable registry = refuse (fail closed). No loss-streak pause
    (Peter, Oct 27: no 3-loss rule)."""
    if GUARD["ok"] is not None:
        return GUARD["ok"], GUARD["why"]
    ok, why = False, ""
    try:
        # Nov 11: NO perf bracket here. This one wrapped bot_orders(), which has its own brackets
        # for the Gmail scan, the private-store read and the backfill - and one of them reused this
        # exact label. PERF sums per label, so the same seconds were counted twice and n showed x2,
        # which read as "bot_orders runs twice per run". It does not: GUARD caches it, once per run.
        # The inflated label also inflated the denominator every other percentage was computed
        # against. Brackets must not nest; the inner three are the accurate, non-overlapping ones.
        # Nov 12 (Peter): live_guards measured 832.2s of a 1012-second pass - 82% - while
        # bot_orders' OWN brackets inside it read 2.6s (Gmail) and 0.2s (private store). So the time
        # is not the registry work; it is the connection around it. Pass 2 of that same run then died
        # with imaplib.IMAP4.abort: socket error: EOF, which points the same way.
        #
        # Timed in four parts and printed LIVE, not accumulated, so a run killed mid-guard still
        # shows how far it got. Measurement only: same calls, same order, same fail-closed outcome.
        _g0 = time.time()
        M = _LazyIMAP()          # dials only if something actually needs Gmail
        _g1 = time.time()
        try:
            ids = bot_orders(M)
            # Nov 12 (Peter: "never assume there are no manual holds"). Resolved HERE, inside the
            # connection's lifetime, because M is closed in the finally below - and resolved in
            # live_guards rather than trusted from main() because live_guards has three callers
            # and only one of them reads manual notes first. The resolver is idempotent, so on the
            # normal path main() has already answered and this costs nothing; when it has not, the
            # store answers without dialling Gmail.
            if MANUAL["ok"] is None:
                manual_holds(M)
            _g2 = time.time()
            print(f"  guard: {_g2 - _g1:7.1f}s for bot_orders (registry read)"
                  f"  [gmail {'OPENED' if M.opened else 'NOT needed'}]", flush=True)
        finally:
            _g2b = time.time()
            M.close()
            print(f"  guard: {time.time() - _g2b:7.1f}s for imap_close", flush=True)
        _g3 = time.time()
        px_live.set_bot_orders(None if ids is None else list(ids))
        book_live.set_exposure(NONPX["today"])
        print(f"  guard: {time.time() - _g3:7.1f}s for exposure calculation"
              f"   |  live_guards total {time.time() - _g0:.1f}s", flush=True)
        # Nov 12 (Peter: "never assume there are no manual holds"). Resolved HERE rather than
        # trusted from main(), because live_guards() has three callers and only one of them reads
        # manual notes first - a flag set elsewhere would be absent on the other two. The resolver
        # is idempotent, so the normal path has already answered and this costs nothing; it uses
        # the SAME lazy connection, which still does not dial when the store can prove
        # completeness.
        if ids is None:
            why = "couldn't read the bot's order registry in Gmail (fail closed)"
        elif INTENT["open"]:
            # Nov 11: a write-ahead intent with no confirmed order. An order of that size may exist
            # at the venue and ProphetX cannot tell us (trades carry no external_id), so the bot's
            # own exposure is uncertain - and uncertain exposure never places. This is what keeps a
            # lost order from accumulating across runs: the SECOND incident cannot happen.
            k, row = next(iter(INTENT["open"].items()))
            lo0 = row.get("live_order") or {}
            why = (f"unreconciled order intent {k} ({lo0.get('book')}, asked "
                   f"${float(lo0.get('asked_stake') or 0):,.2f}, {row.get('decided_utc')}): an order may "
                   f"exist at the venue with no confirmed record. Check My Trades, then clear it with an "
                   f"email whose SUBJECT begins {INTENT_CLEAR_PREFIX} {k}. "
                   + (f"{len(INTENT['open']) - 1} more also open. " if len(INTENT["open"]) > 1 else "")
                   + "No live order will be placed until then (fail closed)")
        elif not MANUAL["ok"]:
            # LAST in the chain on purpose. This blocks as hard as the two above it, but an
            # unreconciled intent is the one Peter can ACT on - it names the key and the clearance
            # subject - and when manual notes were checked first they masked it. Two states with
            # opposite remedies must not collapse into one message; the actionable one wins.
            why = ("couldn't read Peter's manual bet notes from either the private registry or "
                   "Gmail (fail closed): an empty hold list is indistinguishable from 'no manual "
                   "bets', and betting on that assumption duplicates a bet already placed on a "
                   "book the bot cannot read")
        else:
            ok = True
    except Exception as ex:
        why = f"live guard check failed ({str(ex)[:60]}) - fail closed"
    GUARD.update(ok=ok, why=why)
    guard_block_alert(ok, why)
    return ok, why


def guard_block_alert(ok, why):
    """Tell Peter the MOMENT the guard stops all live execution, and again when it clears.

    Nov 28 (Peter). THE DEFECT THIS CLOSES, measured: intent e0c756797cbe4d6d was written at
    2026-11-27T15:21:39Z and blocked every live order and every resting bid in every lane for the
    next 20 hours. Nothing said so. The refusal text existed only inside the per-run report email,
    the Actions log prints counts only, and the run still ends `exit 0` and reports success - so a
    dead bot and an idle market look identical from outside. Peter found it by noticing he had had
    no bets all day.

    Fires on the EDGE, not the state: the registry remembers which block he was told about, so a
    5-minute schedule sends one alarm and one all-clear rather than 288 of each. A change of intent
    id is a new block and alerts again.

    Never gates anything. Every failure here is swallowed: a notifier that cannot send must not be
    able to stop a run, and must not turn a refusal into a pass."""
    try:
        _key = None
        if not ok:
            _k = sorted(INTENT["open"]) if INTENT.get("open") else []
            _key = ("intent:" + ",".join(_k)) if _k else ("guard:" + (why or "unknown")[:60])
        try:
            _prev = registry.guard_block_state()
        except Exception:
            _prev = None          # unknown: alert rather than stay silent (fail closed, loudly)
        _prev_key = (_prev or {}).get("key")
        if _key and _key != _prev_key:
            _age = ""
            if INTENT.get("open"):
                _row = next(iter(INTENT["open"].values()))
                _du = str(_row.get("decided_utc") or "")
                _t = iso_t(_du)
                if _t:
                    _age = f" | age {int((datetime.now(timezone.utc) - _t).total_seconds() // 60)} min (since {_du})"
            _m = ("BOT BLOCKED - NO LIVE EXECUTION IN ANY LANE\n" + (why or "unknown")[:500] + _age
                  + "\nNo order and no resting bid can be placed until this is cleared.")
            tg(_m)
            push("BOT BLOCKED: no live execution", _m, mirror=False)
            registry.put_guard_block(_key)
        elif ok and _prev_key:
            _m = ("BOT RECOVERED - live execution is available again.\n"
                  f"The block that started {(_prev or {}).get('since') or 'earlier'} has cleared.")
            tg(_m)
            push("BOT RECOVERED: live execution available", _m, mirror=False)
            registry.put_guard_block(None)
    except Exception as _ex:
        LOG.append(f"guard-block alert failed ({type(_ex).__name__}) - execution unaffected")


def refuse(r, reason, book=None, **extra):
    """A refused order is a lane event. Nov 11 (Peter): live_play_alert() fires IMMEDIATELY before
    live_order(), and every early refusal here used to return silently - so Peter was told a bet was
    coming and never told it was not. On Nov 11 (Lakers @ Bucks, Under 231.5 at Novig) that silence
    read as a dead bot and he placed the bet by hand, creating a position the registry did not know
    about. A missing refusal message is therefore a correctness risk, not a cosmetic one.

    One message per refusal, lane-tagged, with the reason. Notification only: it changes no decision,
    no price and no size."""
    out = {"status": "refused", "reason": reason}
    if book:
        out["book"] = book
    out.update(extra)
    try:
        if refusal_first(r, reason):
            tg_push("ORDER REFUSED", lane_note(r, "ORDER REFUSED", out, out.get("book") or (r.get("live") or {}).get("book"),
                         None, extra=str(reason)[:200]))
    except Exception as e:
        LOG.append(f"refusal notify failed: {e}")   # never let the notifier change the refusal
    return out


def refuse_untransmitted(r, reason, book=None, **extra):
    """refuse(), plus VOID the write-ahead intent - for refusals that happen BEFORE any venue call.

    Nov 12 (Peter/Muse): "an intent whose order is refused BEFORE submission must not latch." Only
    for sites where no *_place() has run, or where a *_place() returned "refused", which every one
    of them does strictly before its own POST. Never for "error": that request may have landed.

    Deliberately a separate name rather than folding the void into refuse(): refuse() is also
    reached after an order exists, and a void there would clear a latch that is doing its job."""
    _p = r.get("play") or {}
    void_intent((r.get("live") or {}).get("client_id"),
                book or (r.get("live") or {}).get("book") or "?", reason,
                key=_p.get("play_key") or derive_key(_p) or "")
    # Dec 12 (Peter): marked so a BM1 take refused before anything was sent can fall back to its Novig bid (rest_wanted)
    return refuse(r, reason, book=book, **dict({"untransmitted": True}, **extra))


def watchdog_once(now, plays, rplays, feed):
    """The Muse no-verdict watchdog, called from both of main()'s exit paths.

    Nov 11: moved OFF the pre-order path (measured 4.8-24.1s there). Its own email says "This
    blocks nothing - Muse is a veto, so only a DISAGREE stops a play", and read_verdicts() has
    already loaded those vetoes before any evaluation, so nothing downstream waits on it.

    It is a FUNCTION rather than two inline brackets because a perf label used in two places sums
    the same work under one name - the defect that made bot_orders look like it ran twice."""
    if SOURCE not in ("both",):
        return
    with perf("muse watchdog (Gmail)"):
        try:
            muse_watchdog(now, plays, rplays, feed)
        except Exception as ex:
            print(f"muse watchdog failed: {str(ex)[:60]}")


def touch_claims():
    """Re-stamp the token and order completeness claims. Refresh-only: NEITHER can be created here.

    Nov 12 (Peter, Priority 1). handled_pids() already prefers the store - the branch is right
    there, gated on registry.tokens_complete() - but the claim it needs was re-stamped ONLY on
    main()'s busy exit path, after orders. The executor is idle on most runs, so more than
    FRESH_MIN (12 min) routinely passed between one candidate run and the next, the claim expired,
    and the next candidate pass fell back to Gmail: 44.7s of dedupe search on the one path where
    latency decides whether a bet reaches the book before the line moves. The fast path for orders
    made it permanent, because set_tokens_complete() is reachable only inside bot_orders()' GMAIL
    backfill, which the store fast path skips. A loop that fed itself, and the LOG line that said
    so ("dedupe fell back to Gmail: completeness claim missing or stale") was written to a list
    nothing printed until tonight.

    Safety is unchanged because this cannot manufacture completeness. touch_*_complete() refuse
    unless the claim is already valid for the window AND ITS STAMP IS STILL FRESH - an EXPIRED
    stamp is never revived, because only bot_orders()' Gmail backfill may assert completeness
    again. So this extends a live claim hop by hop; it cannot restart a dead one. An invalidate(),
    a failed backfill or a failed token write still sends the next run to Gmail. FRESH_MIN stays
    12. complete_through is never widened. On the idle path this run placed nothing and wrote no
    tokens, so the claim it re-stamps is the same one that was true when the run began.

    That hop-by-hop property is the whole mechanism: the schedule fires every ~5 minutes and
    FRESH_MIN is 12, so idle runs carry the claim forward between candidate runs. Busy runs alone
    are far rarer than 12 minutes apart, which is why the chain broke every time.

    One function, two call sites, for the reason watchdog_once() is one: an inline block repeated
    in two places drifts, and the repo has already paid for that."""
    if not registry.enabled():
        return
    try:
        if not registry.touch_tokens_complete():
            LOG.append("token completeness not re-stamped (no valid claim)")
    except Exception as _tex:
        LOG.append(f"token touch failed: {str(_tex)[:40]}")
    try:
        if not registry.touch_complete():
            LOG.append("order completeness not re-stamped (no valid claim)")
    except Exception as _oex:
        LOG.append(f"order touch failed: {str(_oex)[:40]}")


def run_tokens(results):
    """The dedupe / retry / side-taken tokens this run produced, in the SAME shape fmt() writes
    into the run email. Nov 11: the registry has to learn them or it would answer from an
    ever-staler snapshot while Gmail quietly stayed the only current source.

    Derived from the rendered tag rather than re-deriving the rules, so the two cannot disagree:
    whatever the email records as handled is exactly what the store records as handled."""
    toks = set()
    for r in results or []:
        try:
            toks.update(TOKRE.findall(fmt(r)))
        except Exception:
            continue
    return toks


def fill_reports():
    """Novig + Kalshi fill reporting, moved OFF the critical path (Peter, Nov 11: "stop reading
    emails till we fix this" / "we got to fix this").

    Measured on run 43052291191 from the log's own timestamps: 30s in novig_reports() and 46s in
    kalshi_rest_reports(), both running BEFORE any order work. kalshi_rest_reports() opens its own
    IMAP connection and repeats the SAME scan bot_orders() does - SEARCH "Bets LIVE:" then a full
    RFC822 fetch per email - so a single run was making three or four separate Gmail connections,
    each re-scanning the mailbox from scratch.

    Neither gates an order: both only report fills that already happened, and both dedupe on their
    own token emails, so a run that dies before reaching them simply reports next run. Running them
    after the orders therefore takes ~76s off every play's time-to-order and loses nothing.

    EXEC_FILL_REPORTS=off skips them entirely, for when Peter wants the mailbox left alone. Default
    on, because these are the only notice of a Novig or Kalshi resting fill and that is money
    information - speed is not worth going blind to a fill."""
    if (os.environ.get("EXEC_FILL_REPORTS") or "on").strip().lower() != "on":
        print("fill reports: skipped (EXEC_FILL_REPORTS=off)")
        return
    with perf("novig fill reports (Gmail)", rollup=True):   # encloses the snapshot read bracket
        try:
            novig_reports()
        except Exception as ex:
            print(f"novig report check failed: {str(ex)[:60]}")
    # Nov 27 (Peter): refusal writeback. SEPARATE try from novig_reports() above, deliberately - that
    # one announces to Telegram and this one releases money. A Telegram or Gmail failure must not be
    # able to swallow an exposure release, and vice versa; sharing a try/except is what would let the
    # cheaper of the two take the important one down with it.
    try:
        novig_refusal_writeback()
    except Exception as ex:
        print(f"novig refusal writeback failed ({type(ex).__name__}: {str(ex)[:60]}) - "
              f"nothing released, every reservation stands")
    # Nov 12 (Peter, Step 1): Kalshi reporting moves to the fill-reports workflow. Measured at
    # 518.8s of a 632-second pass - 82% - while gating nothing, and that is what held the run open
    # past the 12-minute registry freshness window and made AGAINST YOUR BET unavailable.
    #
    # The flag is NARROW on purpose: novig_reports() above stays here, because it is 16.8s and it
    # carries the put_venue_ids() venue reconciliation. Default is "on", so the code behaves exactly
    # as before and only the workflow env turns it off - which means this can be reverted by
    # deleting one line of yml, with no code change, if the split ever misbehaves.
    if (os.environ.get("EXEC_KALSHI_REPORTS") or "on").strip().lower() != "on":
        print("kalshi resting-fill reports: handled by the fill-reports workflow (EXEC_KALSHI_REPORTS=off)")
    else:
        with perf("kalshi resting-fill reports (Gmail)", rollup=True):   # encloses sent_tokens
            try:
                kalshi_rest_reports()
            except Exception as ex:
                print(f"kalshi resting-fill check failed: {str(ex)[:60]}")


def static_refusal(r):
    """The refusals decidable from the ALERT ENTRY ALONE - no venue read, no exposure, no run state.

    Nov 12 (Peter). These were checked INSIDE live_order(), which runs AFTER live_play_alert(), so a
    play disqualified only by one of them was announced as a LIVE PLAY with a proposed stake and
    then immediately refused. Both are pure reads of r["entry"] and cannot change between the alert
    and the attempt, so they belong in FRONT of the alert. Returns a reason, or None.

    This decides nothing else. Every other gate in live_order() - the journal latch, EXEC_LIVE,
    live_guards (the daily stop and lane risk), the venue's own price/depth/status re-read - depends
    on run state or the venue and MUST stay exactly where it is.

    Three scopes, deliberately different:

    1. HARD ROCK stays GLOBAL. Peter is limited there, on every lane, so a Hard Rock-priced alert is
       never live whatever lane it came from.
    2. An UNKNOWN after-fee price stays GLOBAL and fail-closed. Not knowing the price is not the
       same as the price being acceptable, and that holds for every lane.
    3. The Oct 27 RETAIL DEADBAND (-119..-110 after fee, non-ProphetX) is now LANE 1 ONLY (Peter,
       Nov 12: "Board V3 should use its own approved eligibility, line-value, pricing, liquidity and
       risk rules"). It was refusing board plays that had already cleared all of those - including
       the Nov 12 Toronto/Philadelphia Under 224.5, which passed the line-value REPLACEMENT maximum
       (Under 225.5 at -117 against a -113 alert) and was then blocked by a filter from another
       lane. lane_of() defaults to "rules", so an unlabelled play keeps the band.
    """
    e = r.get("entry") or {}
    hr = agree_rules.hr_priced(e)   # Oct 27: re-check the PRICING book; unknown = refuse
    if hr is not False:
        return "Hard Rock-priced alert: never live" if hr else "pricing book unknown (fail closed)"
    db = agree_rules.deadband(dict(e, sent_to_phone=True))
    if db is None:
        return "after-fee price unknown (fail closed)"   # GLOBAL: never guess a price, any lane
    if db and lane_of(r) == "rules":
        return "retail deadband: non-ProphetX at -119 to -110 after fee (phase 1 only)"
    return None



# ---------------------------------------------------------------- shared unit ledger (draft PR #10)
def _unit_ledger_mode():
    """off | record | on. Anything unrecognised is OFF - a typo must never switch something on.

    record  every order is WRITTEN to the shared ledger at its full asked stake before it is sent,
            and nothing is refused. This is the transition stage: it closes the gap between the
            seed and enforcement, so an order placed during the cutover counts toward the unit.
    on      the ledger is enforced: no reservation, no order."""
    v = (os.environ.get("EXEC_UNIT_LEDGER") or "off").strip().lower()
    return v if v in ("record", "on") else "off"


# ---------------------------------------------------------------- one play, whatever the feed calls it (Peter, Nov 23)
# The main feed writes "Dallas Mavericks @ Utah Jazz"; the liquidity feed DOGS reads writes "Dallas vs Utah" or
# "Edmonton vs Carolina: Spread". Keyed on the text, a DOGS bet and a Lane 1 / Board bet on the same side of the same
# game each got their own unit in the shared ledger. This is the test the ledger now asks when two keys differ.
# It is deliberately STRICTER than same_bet(): lm.toks() drops "state", so it reads Kansas and Kansas State as one
# team. Here a shorter name matches a longer one only when the extra words are a nickname, never a qualifier that
# makes it a different school. Same sport, same market, same side, both teams paired one-to-one, and the same event
# day (within one day, since two feeds can disagree by minutes around midnight UTC).
_LEDGER_DISTINCT = frozenset((
    "state", "st", "tech", "a", "m", "am", "christian", "southern", "northern", "eastern", "western", "central",
    "international", "atlantic", "coastal", "east", "west", "north", "south", "oh", "ohio", "fl", "valley", "poly",
    "methodist", "baptist", "pacific", "upstate", "ii", "b", "u21", "u23", "women", "w"))


# Dec 7: "Miami Florida" (one feed) and "Miami Hurricanes" (another) were not joined - Wake Forest @ Miami, ACC title
# game. "Florida" after "Miami" names the Hurricanes, the same team a bare "Miami" already reads as. "Miami (OH)" is
# deliberately NOT mapped: it must stay a different team from a bare "Miami".
_LEDGER_QUALIFIED = {"miami": {"florida": "hurricanes", "fl": "hurricanes"}}


def _ledger_words(name):
    t = re.sub(r"\s*[\(\[:|].*$", lambda m: " " + re.sub(r"[^a-z0-9 ]", " ", m.group(0)) if m.group(0).lstrip()[:1] == "(" else "",
               str(name or "").lower())
    t = re.sub(r"(?<=[a-z])\.", "", t)
    for _a, _b in lm.PHRASES:          # "north carolina state" -> "nc state", the feeds' own equivalence
        t = t.replace(_a, _b)
    w = re.findall(r"[a-z0-9]+", t)
    # "Ohio St." / "Ball St" is State; a LEADING "St." is Saint ("St. John's") and is left alone
    ws = {"state" if (x == "st" and i > 0) else x for i, x in enumerate(w)}
    for base, qmap in _LEDGER_QUALIFIED.items():
        if base in ws:
            for q, nick in qmap.items():
                if q in ws:
                    ws.discard(q)
                    ws.add(nick)
    return frozenset(ws)


def _ledger_team_eq(x, y, lg):
    """Two names for ONE team. Equal words, or one inside the other with only nickname words left over; a nickname
    alone ("Hawks") reaches its city through the alias table the feeds already use."""
    wx, wy = _ledger_words(x), _ledger_words(y)
    if not wx or not wy:
        return False
    if wx == wy:
        return True
    table = lm.MLB_ALIAS if lg == "MLB" else ({} if lg == "TENNIS" else lm.ALIAS)
    for small, big in ((wx, wy), (wy, wx)):
        reach = set(big)
        for w in big:
            reach |= set(table.get(w, ()))
        # Kalshi writes "Los Angeles L" / "Los Angeles C": a lone initial stands for a nickname word of the longer name
        init = {w for w in small - reach if len(w) == 1 and any(v.startswith(w) and len(v) > 1 for v in big - small)}
        core = small - init
        if not core or not core <= reach:
            continue
        extra = {v for v in big - small if not any(v.startswith(i) for i in init)}
        if (extra | (core - big)) & _LEDGER_DISTINCT:
            continue
        return True
    return False


def _ledger_same_play(key_a, key_b, same_day=False):
    """Teams, market and side only - the day is checked by the caller, which knows where a day can be read from.

    same_day=True means the caller has READ both games' dates and they are the same day. Two "@" keys that disagree on
    who is home are then ONE game listed two ways - a neutral site (Dec 7: the Big Ten title game was "Indiana @ UCLA"
    on one feed and "UCLA Bruins @ Indiana Hoosiers" on the other) - because a home-and-home's legs are never on the
    same day. Without a read day the home-and-home rule below is unchanged."""
    a, b = str(key_a or "").split("|"), str(key_b or "").split("|")
    if len(a) != 4 or len(b) != 4 or a[0] != b[0] or a[2] != b[2]:
        return False
    lg = a[0].upper()
    ta, tb = lm.split_teams(a[1]), lm.split_teams(b[1])
    if not ta or not tb:
        return False
    eq = lambda x, y: _ledger_team_eq(x, y, lg)
    if eq(ta[0], tb[0]) and eq(ta[1], tb[1]):
        pair = {0: 0, 1: 1}
    elif eq(ta[0], tb[1]) and eq(ta[1], tb[0]):
        # "A @ B" states who is away. Two keys that BOTH say so and disagree are the two legs of a home-and-home
        # (Colorado @ Dallas, then Dallas @ Colorado the next night) - different games. "vs" states no order.
        if " @ " in a[1] and " @ " in b[1] and not same_day:
            return False
        pair = {0: 1, 1: 0}
    else:
        return False
    if a[2] == "total":
        return a[3] == b[3]
    # the side has had its numbers stripped by the shared key ("Philadelphia 76ers" -> "philadelphia ers"), so each
    # team is put through the same stripping before the side is compared with it
    import review_integration as _ri4
    sd = lambda side, team: eq(side, team) or eq(side, _ri4._side_only(team))
    ia = [i for i in (0, 1) if sd(a[3], ta[i])]
    ib = [i for i in (0, 1) if sd(b[3], tb[i])]
    if len(ia) == 1 and len(ib) == 1:
        return pair[ia[0]] == ib[0]
    return False if (ia or ib) else eq(a[3], b[3])   # a side that names neither team is only matched to its twin


def _ledger_day(x):
    t = iso_t(x)
    return t.date() if t else None


def _unit_ledger_matcher(p, order_rows=None):
    """fn(leg, key) for review_unit_reservation.set_play_matcher, for ONE play about to be judged.

    The day of an existing leg comes from the registry order row with the same key (its start_utc); a leg older than
    the registry window falls back to when it was placed. A leg whose day cannot be read at all MATCHES on teams -
    unknown is counted against the budget, never for it."""
    import review_integration as ri
    play_day = _ledger_day((p or {}).get("start_utc"))
    days = {}
    for o in order_rows or []:
        try:
            k, d = ri.key_from_registry(o.get("key")), _ledger_day(o.get("start_utc"))
        except Exception:
            continue
        if d:
            days.setdefault(k, set()).add(d)

    def fn(leg, key):
        if not _ledger_same_play(leg.get("key"), key):
            # Dec 7: a neutral-site game listed home/away both ways is the same play - but ONLY when both days are READ
            # and equal (a home-and-home is never one day). An unread day keeps the old answer.
            known = days.get(leg.get("key"))
            return bool(play_day is not None and known and play_day in known
                        and _ledger_same_play(leg.get("key"), key, same_day=True))
        if play_day is None:
            return True
        known = days.get(leg.get("key"))
        if known:
            return any(abs((d - play_day).days) <= 1 for d in known)
        placed = _ledger_day(leg.get("placed_utc"))
        if placed is None:
            return True
        return -3 <= (placed - play_day).days <= 1
    return fn


def ledger_refusal(r, ex, book):
    """The shared ledger refused AFTER the write-ahead intent was journaled. Nov 28 (Peter).

    THE OUTAGE THIS CLOSES. journal_intent() runs before the ledger is asked, so between it and the
    venue call there is a window where an exception means: intent written, NOTHING SENT. Only one
    exit from that window voided the intent - px_live.place()'s own refusal, 20 lines below. The
    ledger's exit had no handler at all, so a ReservationRefused propagated out of live_order() with
    the intent still open, and live_guards() then refused EVERY live order and EVERY resting bid in
    EVERY lane until Peter cleared it by hand. Intent e0c756797cbe4d6d did exactly that on 27 Nov
    and cost 20 hours of execution across Lane 1, Board V4 and Dogs.

    VOIDING IS SAFE HERE, AND ONLY HERE, BECAUSE NON-SUBMISSION IS PROVEN BY POSITION. Every raise
    this catches happens strictly BEFORE px_live.place() and before live_order_other(r) - the venue
    has not been called, so there is nothing at the venue to reconcile. That is exactly the
    condition void_intent's own docstring requires of its callers. An exception from the dispatch
    itself, or from anywhere after it, is NOT caught here: the order may exist, and an unknown
    outcome must keep blocking until it is reconciled. Ambiguity stays protected.

    This does not weaken the refusal. The order is still refused and still not sent; what changes is
    that one refused order no longer takes every lane down with it."""
    p = r.get("play") or {}
    _cid = (r.get("live") or {}).get("client_id")
    _why = f"shared ledger refused before submission ({type(ex).__name__}: {str(ex)[:120]})"
    _voided = False
    if _cid:
        try:
            _voided = bool(void_intent(_cid, book, _why,
                                       key=p.get("play_key") or derive_key(p) or ""))
        except Exception as _vex:
            _voided = False
            LOG.append(f"intent void FAILED after a ledger refusal ({type(_vex).__name__}) - "
                       f"the latch stays held and the next run will refuse")
    if _cid and not _voided:
        # The void is what stops this becoming a global block, so a FAILED void is itself worth
        # saying out loud rather than leaving in a counts-only log line.
        _m = (f"INTENT NOT VOIDED after a ledger refusal: {_cid} ({book}).\n{_why}\n"
              f"Nothing was submitted, but the latch is still held - live execution will stay "
              f"blocked until it is cleared.")
        try:
            tg(_m)
            push("INTENT NOT VOIDED - execution will block", _m, mirror=False)
        except Exception:
            pass
    # refuse(), NOT refuse_untransmitted(): that helper voids the intent itself, and the void is
    # done above where its success or failure can be seen and reported. Voiding twice would be
    # harmless but would hide a failed void behind a second best-effort attempt.
    return refuse(r, _why, untransmitted=True)   # Dec 12: nothing was sent (see rest_wanted's BM1 fallback)


def _unit_ledger_consume(grant, stake):
    """REVIEW BRANCH ONLY. Consume the reservation immediately before the venue call.

    Finding 1: reserving without consuming left the single-use mechanism inert - the dispatch mark
    was never written, so one reservation could still authorize repeated submissions. Returns the
    stake unchanged when the ledger is off, and in the record-only stage, which refuses nothing."""
    if _unit_ledger_mode() != "on":
        return stake
    import review_integration as ri
    import registry as _reg
    import review_store_registry as _rs
    import review_unit_reservation as _R
    # Dec 13 (Peter, Tampa Bay -1.5 +203, 6:23 AM): the dispatch mark lost the registry's compare-and-swap to an UNRELATED
    # bookkeeping commit and the play was refused and never bid. Retried here, in the caller, with bounded jittered
    # pauses. Every attempt goes back through authorized_stake, which RE-READS the store and re-checks the reservation
    # (including `dispatched`), so a reservation another caller really consumed is still seen and still refused - one
    # reservation, one order. Only a lost compare-and-swap is retried; every other refusal raises at once.
    for _a in range(_R._CAS_ATTEMPTS):
        try:
            return ri.authorized_stake(_rs.RegistryStore(_reg), grant, stake)
        except _R.ReservationRefused as _ex:
            if "compare-and-swap" not in str(_ex) or _a >= _R._CAS_ATTEMPTS - 1:
                raise
            _R._cas_pause(_a)


def _unit_ledger_sweep(store, registry_module, own_cid, strict):
    """Bring the ledger up to date with every write-ahead intent. See review_intents.

    strict=True (enforcing): any failure raises, so the order being judged is refused.
    strict=False (record-only): never raises; a failure prints a count-safe line."""
    try:
        import review_intents as _ri2
        rows = _ri2.read_rows(registry_module)       # pre-order rows live in `orders`
        if rows is None:
            raise RuntimeError("order rows unreadable")
        c = _ri2.sweep(store, rows, exclude_cid=own_cid)
        # Bring legs down to what the venue actually matched, so a cancelled, expired or
        # partly-filled order stops holding a whole unit on its play.
        rc = _ri2.reconcile_outcomes(store, rows)
        if rc.get("reduced_to_fill") or rc.get("released_zero_fill") or rc.get("refused"):
            print(f"unit ledger: reconciled {rc.get('reduced_to_fill', 0)} to fill, "
                  f"released {rc.get('released_zero_fill', 0)}, refused {rc.get('refused', 0)}",
                  flush=True)
        if c.get("added") or c.get("unkeyable"):
            print(f"unit ledger: intent sweep added {c.get('added', 0)}, "
                  f"unkeyable {c.get('unkeyable', 0)}", flush=True)
        return c
    except Exception as ex:
        if strict:
            raise RuntimeError(f"shared ledger: intent sweep failed ({type(ex).__name__}) - "
                               f"refusing to submit against an incomplete ledger") from None
        print(f"unit ledger: INTENT SWEEP FAILED ({type(ex).__name__})", flush=True)
        return None


def _unit_ledger_record(r, path, book=None):
    """Record-only stage. Writes the order to the ledger; NEVER raises and never blocks an order.

    A write that fails is counted in the log (a count, nothing else) so it can be seen and the
    order added by hand - the catch-up cannot see it, because it only adds orders placed before
    recording began."""
    try:
        import review_integration as ri
        import registry as _reg
        import review_store_registry as _rs
        import review_unit_reservation as _res
        lv, p = r.get("live") or {}, r.get("play") or {}
        _unit_ledger_sweep(_rs.RegistryStore(_reg), _reg, lv.get("client_id"), strict=False)
        _id = derive_key(p) or p.get("play_key") or lv.get("cid")
        key = ri.key_from_registry(derive_key(p) or p.get("play_key"))
        _res.record_unconditional(
            _rs.RegistryStore(_reg), key, f"{path}|{_id}|{lv.get('line')}|{lv.get('shown')}",
            lv.get("risk"), lv.get("shown"), lv.get("unit") or LIVE_UNIT,
            ri.actor_for("sharp-monitor", path, book or lv.get("book")),
            intent_cid=lv.get("client_id"))
        print("unit ledger: order recorded (record-only stage)", flush=True)
    except Exception as ex:
        print(f"unit ledger: RECORD FAILED ({type(ex).__name__}) - order proceeds unrecorded",
              flush=True)
    return None


def _unit_ledger_guard(r, path, book=None, stake=None, shown=None, unit=None):
    """REVIEW BRANCH ONLY. Reserve this play's capacity in the SHARED ledger before dispatch.

    Returns None when EXEC_UNIT_LEDGER is off, which is the default and which makes every caller
    behave exactly as main does today. When it is on, a refusal RAISES and the order is not sent.

    The store is the file registry.py already uses - faros4life/novig-runner
    registry/bot_registry.json, whose writes take the blob sha as an optimistic lock - so this and
    the home runner reserve against ONE budget rather than two. The ledger blocks until it has been
    seeded with the orders that already exist (review_unit_reservation.backfill), because a fresh
    ledger would otherwise read every play as having its full unit free."""
    # Finding 4: reading the flag through the module means an import failure LOOKS like "off".
    # The flag is read directly from the environment, so if it is ON and the modules are missing the
    # guard RAISES instead of waving the order through.
    _mode = _unit_ledger_mode()
    if _mode == "off":
        return None
    if _mode == "record":
        return _unit_ledger_record(r, path, book)
    try:
        import review_integration as ri
        import registry as _reg
        import review_store_registry as _rs
    except Exception as ex:
        raise RuntimeError(
            f"EXEC_UNIT_LEDGER is on but the shared-ledger modules are unavailable "
            f"({type(ex).__name__}) - refusing to submit unguarded") from None
    if not ri.enabled():
        return None
    lv, p = r.get("live") or {}, r.get("play") or {}
    store = _rs.RegistryStore(_reg)
    # Finding 2: the LINE is deliberately NOT in the key. Under 225.5 and Under 226.5 on the same
    # side of one game are overlapping exposure, not two budgets.
    # Identity comes from derive_key(), through the one shared function - never assembled here.
    # (This used to pass p.get("market") or "total": a play has no "market", so spreads and
    # moneylines were keyed as totals and could not match the backfill or the Novig runner.)
    key = ri.key_from_registry(derive_key(p) or p.get("play_key"))
    # The leg id must be UNIQUE PER ORDER. derive_key() can return None, and two different bets
    # sharing a null id would collide on the idempotent path and be re-granted as if they were a
    # retry of one another. No identity means no order.
    # derive_key() is LINE- and PRICE-BLIND: "Under 225.5 (-110)" and "Under 226.5 (-108)" derive
    # the same key. Using it alone as the leg id made a second, genuinely different order look like
    # a retry of the first, and the idempotent path re-granted it on a spent budget. The leg id
    # must identify THE ORDER. A true retry sends the same line and price and still matches.
    _id = derive_key(p) or p.get("play_key") or (r.get("live") or {}).get("cid")
    if not _id:
        raise RuntimeError("shared ledger: no order identity for this play - refusing to submit")
    # `shown` joins the ledger identity, so on the rest-only path it degraded to "...|None". It now
    # follows the same explicit value the reservation uses; on the take path the two are the same
    # read, so that identity string is unchanged.
    _id = f"{_id}|{lv.get('line')}|{lv.get('shown') if shown is None else shown}"
    if lv.get("lane") == "bm1" and lv.get("bm1_round"):
        # Dec 6: a BM1 re-post round is a NEW order. At an unchanged fair its id would otherwise equal the ended round's,
        # and reserve() would hand back that terminal leg instead of judging this one against the play's budget.
        _id = f"{_id}|r{int(lv['bm1_round'])}"
    # Every earlier order ATTEMPT is swept into the ledger before this one is judged: an older run
    # still in flight, a record that failed, an order placed just before enforcement began. Each
    # wrote a write-ahead intent, and an intent with no ledger entry is exposure not yet counted.
    # If that cannot be established, this order is refused - fail closed.
    import review_unit_reservation as _resm
    _resm.set_play_matcher(None)   # never judge this play, or sweep, with the previous play's matcher
    _unit_ledger_sweep(store, _reg, lv.get("client_id"), strict=True)
    # Nov 23 (Peter): the budget is read across every spelling of this play. The matcher is built from the same
    # order rows the sweep just read; if they cannot be read the order is refused - a budget judged on the exact
    # text alone is the defect this closes.
    import review_intents as _ri3
    _rows = _ri3.read_rows(_reg)
    if _rows is None:
        raise RuntimeError("shared ledger: order rows unreadable - cannot match this play across feeds, refusing")
    _resm.set_play_matcher(_unit_ledger_matcher(p, _rows))
    # Nov 27 (Peter): "Fix shared-ledger sizing on the resting-only path. Use the actual computed
    # resting stake, approved fee-adjusted limit price and applicable strategy unit. Never substitute
    # guessed values for missing exposure information."
    #
    # MEASURED, end to end, with EXEC_UNIT_LEDGER=on. On the rest-ONLY path r["live"] is
    # {go: False, lane, why}: no "risk", no "shown", no "unit", because nothing priced a take. The
    # three reads below therefore called the shared ledger with (None, None, LIVE_UNIT).
    # review_unit_reservation raises ExposureUnknown("stake") on the None stake and this function
    # re-raises, so the exception escaped rest_bid entirely - a SKIP "error: stake" row and a
    # STOP-worthy "LIVE PLAY ERROR" push instead of a refusal, with the |rest submission claim left
    # HELD, so the next run refused with "another run is already posting this resting bid".
    #
    # That makes it a blocker for DOGS specifically: dogs_gate refuses unless the ledger is
    # ENFORCED, so there was no configuration in which a DOGS rest-only bid could be placed - ledger
    # off, dogs_gate refuses; ledger on, this raises. Every other test of rest_bid runs with the
    # ledger off (test_rest_lane_caps says so in its own docstring), which is why it stayed hidden.
    #
    # A caller that knows the real figures passes them. NOTHING is inferred when they are absent: an
    # explicit caller whose values are missing or not finite positive REFUSES, because the only
    # substitution available here is LIVE_UNIT, and silently reserving Lane 1's $300 against a $200
    # lane is exactly the guessed value the instruction forbids. The take path passes nothing and
    # reads lv as before, so its sizing and its ledger identity are byte-for-byte unchanged.
    _explicit = not (stake is None and shown is None and unit is None)
    _stake = lv.get("risk") if stake is None else stake
    _shown = lv.get("shown") if shown is None else shown
    _unit = (lv.get("unit") or LIVE_UNIT) if unit is None else unit
    if _explicit:
        for _nm, _v in (("stake", _stake), ("unit", _unit)):
            try:
                _f = float(_v)
            except (TypeError, ValueError):
                raise RuntimeError(f"shared ledger: {path} {_nm} is unreadable ({_v!r}) - refusing")
            if not (math.isfinite(_f) and _f > 0):
                raise RuntimeError(f"shared ledger: {path} {_nm} is not a finite positive number "
                                   f"({_v!r}) - refusing")
        if _shown is None:
            raise RuntimeError(f"shared ledger: {path} has no limit price to reserve against - refusing")
    # Nov 29 (Peter, "happening again"). The leg id is path|play|line|price, identical on every
    # attempt, so that a TRUE retry of one attempt stays idempotent. But once an attempt is refused
    # before submission its leg goes terminal (void / refused, released never_submitted) - and every
    # later attempt at the same price then reserve()s straight back onto that DEAD leg: reserve()
    # returns it as an idempotent grant and authorize() refuses it as "no longer active (status void)".
    # MEASURED on Lane 1 Titans/Jaguars Under 48.5 -120: the 8:57 attempt was refused by the daily
    # stop, voided, and the 8:58 retry hit exactly that. The play could never be retried at that price.
    #
    # So only when the deterministic id is held by a leg PROVEN terminal, this attempt gets its own id,
    # suffixed with its write-ahead intent's client id. Void/refused legs hold no capacity, so the
    # budget is unchanged. Any doubt - unreadable registry, no client id, a live or open prior - keeps
    # the old id and the old refusal: this can only unblock a play, never double one.
    _lid = f"{path}|{_id}"
    # Dec 4 (Lane 1 Spurs/Mavericks U223.5 refused twice): this used to read `_reg.get(...)` - `_reg` is the
    # registry MODULE, not its data, so the lookup always raised, `_dead` was always None, and a retry after a
    # voided leg landed on the dead leg ("reservation is no longer active (status void)"). The Nov 29 test only
    # checked the source text. It now reads the ledger through the same store the reservation uses.
    try:
        _st, _ver = store.read()
        _dead = next((l for l in ((_st or {}).get("legs") or [])
                      if str(l.get("leg_id")) == _lid
                      and str(l.get("status") or "").lower() in ("void", "refused")), None)
    except Exception:
        _dead = None
    if _dead is not None and lv.get("client_id"):
        _lid = f"{_lid}|{lv.get('client_id')}"
    try:
        return ri.guard_or_refuse(store, key, _lid,
                                  _stake, _shown, _unit,
                                  actor=ri.actor_for("sharp-monitor", path, book or lv.get("book")),
                                  intent_cid=lv.get("client_id"))
    except Exception:
        # This attempt will not be sent. Say so in the ledger, or its intent would later be swept
        # in as if it were an order.
        try:
            import review_intents as _ri2
            _ri2.mark_refused(store, lv.get("client_id"))
        except Exception:
            pass
        raise


def live_order(r):
    """Phase-1 live order (only when EXEC_LIVE is on): ProphetX here, Kalshi / Polymarket US via live_order_other (Oct 28).
    Returns the order record for the email/ledger."""
    lv, p = r["live"], r["play"]
    if only_lane_why(r):      # Dec 24 (Peter): one lane only - before every other gate
        return refuse(r, only_lane_why(r), untransmitted=True)
    if k12_nhl_paper(r):      # Dec 17: 12K NHL is paper only - first gate, nothing can be sent
        return refuse(r, K12_NHL_PAPER_WHY, untransmitted=True)
    if l1_nba_unders_paper(r):   # Dec 18: Lane 1 NBA unders paused - paper only, nothing can be sent
        return refuse(r, L1_NBA_UNDERS_PAPER_WHY, untransmitted=True)
    if journal_latch_why():   # Nov 11: a lost durable row means unknown exposure - place nothing more.
        return refuse(r,                      # First gate, so no other refusal reason can mask it.
                      f"order journal failed earlier this run ({journal_latch_why()}) - no further "
                      f"orders until the next run's registry read reconciles exposure")
    if positions_block_why():   # Dec 17: unreadable positions block EVERY live order, on every venue
        return refuse(r, positions_block_why(), untransmitted=True)
    # Oct 27: the pricing book and the band are RE-CHECKED at placement, not trusted from the
    # pre-alert pass. Same shared function, so the two checks can never drift apart - a play that
    # the caller let through still cannot be placed if the entry says no.
    _sr = static_refusal(r)
    if _sr:
        return refuse(r, _sr)
    if not px_live.LIVE:
        return {"status": "dry", "reason": "live is off"}
    g_ok, g_why = live_guards()
    if not g_ok:
        return refuse(r, g_why)
    # Nov 11 (Peter, check 8): the venue's own price/depth/status, re-read NOW. Covers every book,
    # so it sits before the dispatch. On success the order is sized from the FRESH levels.
    rv_ok, rv_why, fresh = revalidate(r, lv.get("risk"))
    if not rv_ok:
        return refuse(r, rv_why, revalidated=False)
    if isinstance(lv.get("px"), dict):
        lv["px"] = dict(lv["px"], buy=fresh.get("buy_levels") or [],
                        am=fresh.get("best_price_american"),
                        shown=fresh.get("best_price_american_displayed") or fresh.get("best_price_american"))
    lv["reval"] = rv_why
    # Nov 11 (Peter): WRITE-AHEAD. The durable record is a precondition of the order, not a
    # consequence of it. If this cannot be stored, nothing is submitted - so a lost record can
    # never mean untracked exposure. Both lanes pass through here, before the book dispatch.
    i_ok, cid = journal_intent(r, lv.get("book", "prophetx"), lv.get("risk"))
    if not i_ok:
        return refuse(r, "could not store the pre-order record - nothing was submitted (fail closed)")
    lv["client_id"] = cid
    if lv.get("book", "prophetx") != "prophetx":
        # Nov 28 (Peter): the reservation moved INSIDE live_order_other, where the ladder plan
        # has already sized the order. See the note there. Reserving the whole unit here, before
        # that sizing, is what refused a legitimate cross-venue remainder.
        return live_order_other(r)
    strike, limit, stake = px_limit(lv["px"], lv["risk"])
    if not strike or stake < MIN_TAKE - 0.01:
        return refuse_untransmitted(r, f"ProphetX ladder can't cover ${MIN_TAKE:.0f}+ at the alert number (have ${stake:.2f})", book="prophetx")
    label = f"{p.get('sport')} {p.get('game')} | {bet_text(r, lv['line'], limit)}"
    # --- draft PR #10, flag-gated off. Finding 3: reserve LATE - every static, live and
    # revalidation gate above has already decided this order IS being sent, so a refusal path never
    # consumes capacity. Finding 1: the grant is CONSUMED here, which is what makes it single-use.
    try:
        _led = _unit_ledger_guard(r, "live_order", "prophetx")
        lv["_ledger_grant"] = _led   # Nov 25: live_remainder settles this leg to its actual fill
        stake = _unit_ledger_consume(_led, stake)
    except Exception as _lex:
        return ledger_refusal(r, _lex, "prophetx")
    _sub_t = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")   # Nov 26 (Peter): submit time, logging only
    res = px_live.place(strike, limit, stake, label)
    res = dict(res, submitted_utc=_sub_t, answered_utc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if res.get("status") == "refused":   # Nov 11: a refusal is a lane event too
        # Nov 12 (Peter/Muse): px_live.place() returns "refused" before its own submit call, so the
        # write-ahead intent must be voided or it latches every later live order. Unconditional:
        # the notification is deduped per play and reason, the latch release must not be.
        void_intent(lv.get("client_id"), "prophetx", res.get("reason"),
                    key=p.get("play_key") or derive_key(p) or "")
        if refusal_first(r, res.get("reason")):
            tg_push("ORDER FAILED", lane_note(r, "ORDER FAILED - REFUSED BEFORE SUBMISSION", res, "prophetx",
                                               limit, extra=str(res.get("reason"))[:200]))
    if res["status"] == "placed":
        fs, ap = res.get("filled_stake") or 0, res.get("avg_price")
        if fs and ap:
            win = (fs * 100 / abs(ap) if ap < 0 else fs * ap / 100) * 0.98
            _n, _h = lane_note(r, "FILLED", res, "prophetx", limit,
                               extra="Send STOP on ntfy to pause."), "FILLED"
        else:
            # Nov 19 (Peter, item 1): same split as the other venue path. The old head said NO
            # FILL and then appended "Fill read failed" - the headline asserted a fact the body
            # retracted, and the headline is what reaches the lock screen.
            if res.get("fills_read") and res.get("filled_stake") is not None:
                _n, _h = lane_note(r, "NO FILL", res, "prophetx", limit,
                                   extra="Venue confirms zero matched quantity at this price."), "NO FILL"
            else:
                _n, _h = lane_note(
                    r, "STATUS UNKNOWN - VERIFY", res, "prophetx", limit,
                    extra=("The venue fill read FAILED, so whether this matched is UNKNOWN.\n"
                           "This is NOT a no-fill - check My Trades before acting on it.")), "STATUS UNKNOWN"
        # Nov 12 (Peter, only live + actionable): ntfy says exactly what Telegram says (it used to be a shorter
        # "PLACED:" restatement, even when nothing filled). Nov 12 (Peter: "no fill i dont need"): a NO FILL is
        # not sent to either channel; it is still journaled and returned to the run below.
        # Nov 19 (Peter, A): one notification per real state transition. The token carries the
        # state, so a repeated poll or a restart is suppressed while UNKNOWN -> FILLED still sends.
        if (_h == "FILLED" or not res.get("fills_read")) and notify_once(p, _h, res):
            tg(_n)
            push(f"{_h}: " + bet_text(r, lv["line"], limit)[:60], _n, mirror=False)
    elif res["status"] == "error":
        _n = lane_note(r, "ORDER ERROR", res, "prophetx", limit,
                       extra=f"{res['reason'][:200]}\nRESULT UNKNOWN: the order may or may not exist at the venue. Check My Trades before retrying.")
        tg(_n)
        push("LIVE ORDER ERROR: " + (p.get("bet") or "")[:50], _n, mirror=False)
    # Nov 27 (Peter, fix 4): "Unread or ambiguous fills must remain reserved at the appropriate
    # exposure, never zero." px_live.live_order() initialises filled=0.0 and returns
    # fills_read = (mine is not None), so when trades() fails the record is filled_stake 0.0 with
    # fills_read False - a READ ZERO in shape, an UNKNOWN in fact. Every exposure consumer keys on
    # "filled_stake is None" to mean unknown, so such an order booked ZERO against the lane cap, the
    # daily stop and the per-play budget, while its own notification said "STATUS UNKNOWN - VERIFY".
    # Two states with opposite remedies, collapsed into one value. live_order_other has nulled this
    # since it was written; the ProphetX path never did.
    if res.get("status") == "placed" and not res.get("fills_read"):
        res["filled_stake"] = None   # unknown fill: everything asked stays reserved
    out = dict(res, asked_stake=stake, limit=limit, book="prophetx")
    if out.get("status") == "placed":   # Nov 11: durable registry row NOW, before anything can kill the run
        out["journaled"] = journal_order(r, out, cid=lv.get("client_id"))
    return out


def _got(o):
    """Dollars an order took: filled if read, everything asked if unknown (Novig via the home PC, unread fills)."""
    if not o or o.get("status") != "placed":
        return 0.0
    if o.get("sent_to_runner") or o.get("filled_stake") is None:
        return float(o.get("asked_stake") or 0)
    return float(o.get("filled_stake") or 0)


def _remainder_settle_first(lv, first):
    """Nov 25, 2026 (Packers/Rams Under 44.5): ProphetX filled part of the unit and the remainder
    went to Novig, where the shared ledger refused it with 0u free - the ProphetX leg still held its
    FULL asked stake. ProphetX orders are fillOrKill, so the unmatched part was killed at submit and
    is not exposure. Settle that leg to the fill this function already sizes the remainder from.

    Only on a READ fill (fills_read True), exactly the read live_remainder trusts for `got`, so the
    ledger and the remainder size can never disagree. Fails safe: if this cannot be recorded the leg
    keeps its full hold and the remainder is refused, as before. Never touches any other venue."""
    g = lv.get("_ledger_grant")
    if g is None or lv.get("book") != "prophetx" or first.get("fills_read") is not True:
        return False
    f = first.get("filled_stake")
    if f is None:
        return False
    try:
        import registry as _reg
        import review_store_registry as _rs
        import review_unit_reservation as _R
        st = "filled" if float(f) > 0 else "cancelled"
        ev = (f"prophetx fillOrKill {first.get('order_id')}: filled {float(f):.2f} of "
              f"{float(first.get('asked_stake') or 0):.2f}, rest killed at submit")
        for _a in range(5):
            try:
                _R.record_outcome(_rs.RegistryStore(_reg), g.key, g.leg_id, st, float(f), True, ev)
                LOG.append("remainder: first leg settled to its fill in the shared ledger")
                return True
            except _R.ReservationRefused as ex:
                if "compare-and-swap" not in str(ex):
                    raise
                _R._cas_pause(_a)
    except Exception as ex:
        LOG.append(f"remainder: first leg NOT settled ({type(ex).__name__}) - it keeps its full hold")
    return False


def _remainder_cap(lv, c):
    """Largest stake the shared ledger can still reserve for this play at venue c's price, or None
    when the ledger is off or cannot answer (the reservation itself then decides, fail closed)."""
    g = lv.get("_ledger_grant")
    if g is None:
        return None
    try:
        import registry as _reg
        import review_store_registry as _rs
        import review_unit_reservation as _R
        return float(_R.cap_for(_rs.RegistryStore(_reg), g.key, c.get("shown") or c.get("am"),
                                lv.get("unit") or LIVE_UNIT))
    except Exception:
        return None


def live_remainder(r):
    """Oct 28 (Peter): the unit is $200 total per play across venues. After the best book's fill, take what's left on
    the next live books at the alert number or better (each its own threshold), skipping remainders under MIN_TAKE.
    Stops at the first refusal or error (fail closed)."""
    lv, more = r["live"], []
    first = lv.get("order") or {}
    if first.get("status") != "placed":
        return more
    target = lv["risk"]
    used = {lv["book"]}
    got = _got(first)
    # Nov 18 (Peter): position in the route is NOT reach. "Fourth of four" does not establish that a
    # venue was ever offered the order - the unit may already be full by the time its turn comes, and
    # that is a different finding with a different fix from "reached and lost on price". So every
    # candidate is recorded as reached or not, and the reason it was not.
    QSTAT[(lv["book"], "reach", "filled first (its own order)")] += 1
    _remainder_settle_first(lv, first)
    lv["_claim_cid"] = lv.get("client_id")
    _stopped = None
    for c in (r.get("lcs") or []):
        rem = round(target - got - sum(_got(o) for o in more), 2)
        if rem < MIN_TAKE - 0.01:
            _stopped = "unit already filled"
            break
        if c["book"] in used:
            continue
        # Nov 25: the remainder is sized in STAKE, but the unit is a TO-WIN budget; at a better
        # price on the next venue the same stake wins more and the ledger refused it by ~0.01u
        # (205 at -113 vs 0.59u free). Trim to what the shared ledger says is free, at this
        # venue's own price. Advisory only - the reservation still decides.
        _cap = _remainder_cap(lv, c)
        if _cap is not None:
            rem = min(rem, int(_cap * 100) / 100.0)
            if rem < MIN_TAKE - 0.01:
                _stopped = "unit already filled (shared ledger)"
                break
        used.add(c["book"])
        QSTAT[(c["book"], "reach", "reached with a usable remainder")] += 1
        save = dict(lv)
        lv.update(book=c["book"], px=c, ids=c.get("ids") or {}, risk=rem, line=c["line"], am=c["am"], shown=c["shown"])
        try:
            o = live_order(r)
        finally:
            lv.update({k: save[k] for k in ("book", "px", "ids", "risk", "line", "am", "shown")})
        o = dict(o, book=o.get("book") or c["book"])
        more.append(o)
        if o.get("status") != "placed":
            _stopped = f"stopped: {str(o.get('status'))[:18]}"
            break
    lv.pop("_claim_cid", None)
    # Whatever was never reached, and why. Without this, a venue that is always last and always full
    # looks identical to one that was offered the order and refused it.
    try:
        for c in (r.get("lcs") or []):
            if c["book"] not in used:
                QSTAT[(c["book"], "reach", f"NOT reached - {_stopped or 'route exhausted'}")] += 1
    except Exception:
        pass
    return more


def live_order_other(r):
    """Oct 28 (Peter): phase-1 live fill on Kalshi or Polymarket US when that book has the best after-fee price.
    Same unit, cap, STOP and daily stop (book_live counts these dollars as lost until settled)."""
    lv, p = r["live"], r["play"]
    if only_lane_why(r):      # Dec 24 (Peter): one lane only - the remainder legs come straight here
        return refuse_untransmitted(r, only_lane_why(r), book=lv.get("book"))
    book, ids = lv["book"], lv.get("ids") or {}
    name = BOOK_NAME.get(book, book)
    limit_cost, count = book_live.plan(lv["px"].get("buy"), lv["px"].get("thr"), lv["risk"],
                                       min_order=MIN_ORDER, slip=BEST_SLIP)   # Nov 11: price-first
    _bm1_limit_raised = False
    if book == "novig" and limit_cost and lane_of(r) == "bm1":
        _fc = bm1_floor_cost(r)   # Dec 10 (Peter, "GO"): BM1's limit sits at the alert price, never worse
        if _fc:
            # Dec 13 (Falcons @ Browns Over 36.5, alert -110 = 0.5238): Novig answered HTTP 400 INVALID_PRICE, "price is
            # not on the submittable price grid", and the order never reached the book. The 0.001 tick assumed on Dec 10
            # is wrong - the grid is 0.005 or 0.01. Snap DOWN to the grid seen on the live book: still never worse than
            # the alert price (the Dec 10 rule), now also a price Novig will accept.
            _fc = novig_grid_snap(_fc, lv["px"].get("buy") or [])
        if _fc and _fc > limit_cost:
            lv["bm1_best_cost"] = limit_cost
            limit_cost = _fc
            _bm1_limit_raised = True
    stake = round(count * limit_cost, 2) if limit_cost else 0.0
    if not limit_cost or stake < MIN_TAKE - 0.01:
        return refuse_untransmitted(r, f"{name} ladder can't cover ${MIN_TAKE:.0f}+ at the alert number (have ${stake:.2f})", book=book)
    # RESERVE WHAT THIS ORDER ACTUALLY ASKS, not the whole unit. Nov 28 (Peter), measured:
    #
    # NBA Oklahoma City Thunder @ Milwaukee Bucks, Under 224.5, alert -126, unit $360. The caller
    # reserved the FULL $360 before the ladder had been consulted; book_live.plan() then found only
    # $53.96 available at -120 and that is all that was sent. The remaining $306.04 was eligible on
    # Kalshi at -126 - equal to the alert - and live_remainder was refused with
    # "per-play unit budget: 0.0000u free, 0.8719u requested", because the first leg still held the
    # whole unit against an order using 15% of it. $53.96 + $306.04 = $360.00 exactly.
    #
    # Shrinking the hold afterwards is NOT the fix and is not available: review_unit_reservation
    # has no shrink path by design ("releasing capacity and cancelling an order are different
    # actions and the second is not authorized"), and _remainder_settle_first is deliberately
    # ProphetX-only because fillOrKill proves the unmatched part is not exposure - Novig proves no
    # such thing. So the reservation simply moved to AFTER the size is known, which is exactly what
    # the ProphetX path has always done (px_limit sizes, then the guard reserves).
    #
    # Nothing is released early and nothing is assumed: a leg still holds its full asked stake
    # until the venue says otherwise, an unknown fill still reserves everything asked, and the
    # combined cross-venue total still cannot exceed the unit - it is now the sum of what each leg
    # actually asked rather than one leg holding the lot. A ladder too thin to reach MIN_TAKE
    # returns above, so a refused order now reserves nothing at all.
    try:
        if _bm1_limit_raised:
            # Dec 12 (Peter, 4:05 PM - BM1 Nashville ML refused twice: "stake 162.18 exceeds the reserved 156.0"). Since
            # Dec 10 BM1's Novig limit sits at the ALERT price while the contract count stays as sized at the best
            # price (Peter's GO), so the order asks count x limit - more than lv["risk"], which is what this guard
            # reserved, and every BM1 Novig take priced better than its alert was refused before it was sent. The
            # reservation is now what THIS ORDER ACTUALLY ASKS at its limit (the rule stated above): the stake at the
            # limit price, against BM1's own unit. Count, limit and every guard check are unchanged.
            _lo = _unit_ledger_guard(r, "live_order_other", book, stake=stake, shown=int(lm.american(limit_cost)),
                                     unit=live_unit(lv, lv.get("lane") or lane_of(r)))
        else:
            # Dec 16 (Peter, "fix it" - Lane 1 Cavaliers @ Magic Under): this branch still reserved lv["risk"], the
            # WHOLE unit, though the order asked only `stake` (Novig had $9.90 at the number). The leg was written
            # asked_stake 100 / dispatched 9.90, so the remainder's resting bid was refused "0.0000u free". The
            # reservation is what THIS ORDER ACTUALLY ASKS, as the rule above and the BM1 branch already do. Price
            # and unit are read from lv exactly as before, so the ledger identity is unchanged.
            _lo = _unit_ledger_guard(r, "live_order_other", book, stake=stake)
        lv["_ledger_grant"] = _lo        # lets _remainder_cap size the next venue's leg
        _auth = _unit_ledger_consume(_lo, stake)
    except Exception as _lex:
        return ledger_refusal(r, _lex, book)
    # The venue is sent `count` contracts, never `stake`, so an authorization smaller than the ask
    # has to be converted back into contracts or it changes nothing at all. The OLD code discarded
    # _unit_ledger_consume's return value entirely, which made the authorized amount cosmetic on
    # this path. Round DOWN: authorizing 2.7 contracts may never send 3.
    if _auth is not None and float(_auth) < stake - 0.01:
        count = int(float(_auth) // limit_cost)
        stake = round(count * limit_cost, 2)
        if stake < MIN_TAKE - 0.01:
            return refuse_untransmitted(
                r, f"{name}: shared ledger authorized ${float(_auth):.2f}, under the ${MIN_TAKE:.0f} "
                   f"minimum at this price", book=book)
    limit_am = lm.american(limit_cost)
    label = f"{p.get('sport')} {p.get('game')} | {bet_text(r, lv['line'], limit_am)}"
    # Nov 19 (Peter, item 3): a TAKE order had no ORDER stage at all - the thread jumped from the
    # LIVE PLAY trigger straight to a fill or a non-fill, so there was no record on the phone of
    # what was actually attempted, at what price, for how much. The resting lane has always had
    # this message; takes did not. Sent BEFORE the venue call, so an order that errors or hangs is
    # still one Peter saw go out. Notification only: it reads what the plan already decided and
    # changes no value.
    try:
        _sub = "\n".join(x for x in [
            f"{lane_tag(r)}ORDER ATTEMPT - PENDING - TAKE on {name}",
            f"{p.get('sport') or ''} {p.get('game') or ''}".strip(),
            bet_text(r, lv.get("line"), limit_am) or (p.get("bet") or ""),
            f"requested ${float(lv['risk']):,.2f} at limit {int(limit_am):+d}" if lv.get("risk") is not None
            else f"limit {int(limit_am):+d}; requested stake not recorded",
            "status PENDING - this is an ATTEMPT. The venue has not answered and may never "
            "have received it; acceptance is reported separately below.",
            f"submitted {datetime.now(timezone.utc).astimezone(lm.ET):%-I:%M:%S %p} ET",
            f"ID: {play_id(p)}",
        ] if x)
        if notify_once(p, "ORDER ATTEMPT", {"order_id": "", "filled_stake": None}):
            tg(_sub)
            push(f"{lane_tag(r)}ORDER ATTEMPT on {name}: " + (p.get("bet") or "")[:40],
                 _sub, mirror=False)
    except Exception as _sx:   # a notifier must never change an order outcome (Peter, rule 8)
        LOG.append(f"order-attempt notice failed: {type(_sx).__name__}")
    if book == "kalshi":
        kb = ids.get("kalshi_buy") or []
        if len(kb) != 1:
            return refuse_untransmitted(r, "Kalshi market ambiguous (not exactly one market) - fail closed", book=book)
        res = book_live.kalshi_place(kb[0]["ticker"], kb[0]["buy"], limit_cost, count, label)
    elif book == "polymarket_us":
        if not ids.get("market_slug") or ids.get("long_side") is None:
            return refuse_untransmitted(r, "Polymarket US market unknown - fail closed", book=book)
        res = book_live.pmus_place(ids["market_slug"], bool(ids["long_side"]), limit_cost, count, label)
    elif book == "novig":   # Novig contracts pay 1c: plan() counted $1 contracts, so x100
        if not ids.get("outcome_id"):
            return refuse_untransmitted(r, "Novig outcome unknown - fail closed", book=book)
        _gtt = novig_take_ttl_ms(r, limit_cost)   # Dec 10 (Peter): fill what's there, rest the rest
        res = book_live.novig_place(ids["outcome_id"], limit_cost, count * 100, label, _gtt, derive_key(p) or "")
        if _gtt:
            res = dict(res, take_gtt=True, bm1_take_gtt=(lane_of(r) == "bm1"),
                       expires_utc=(datetime.now(timezone.utc) + timedelta(milliseconds=_gtt)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    else:
        return refuse_untransmitted(r, f"no live order code for {name}", book=book)
    res = dict(res, book=book, answered_utc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))   # Nov 26: log only
    # Nov 19 (Peter, safeguard 1): "ORDER ACCEPTED or ORDER FAILED as supported by actual
    # evidence." The three venue outcomes are NOT symmetrical and must not be flattened into one
    # head, so only the case that had NO closing message gets one here:
    #   placed  -> closed below. What "placed" proves differs BY VENUE, see the split.
    #   refused -> novig_place / kalshi_place / pmus_place each return "refused" strictly BEFORE
    #              their own POST, so nothing reached the venue. Proven non-submission, and the
    #              only state where FAILED is a true word. Its existing ORDER REFUSED message
    #              (deduped per play and reason) carries that, renamed below rather than doubled.
    #   error   -> the call broke. book_live's own words: the order "may or may not exist at the
    #              venue". FAILED there would assert non-submission we cannot support - the same
    #              false claim as the NO FILL this work removed - so the existing ORDER ERROR
    #              message, which already says RESULT UNKNOWN, stands unchanged.
    if res.get("status") == "placed":
        try:
            # Novig: order_id is a LOCALLY generated client id and venue_order_id is None - the
            # order was handed to the home runner and the venue has not answered. Calling that
            # acceptance would be the same unsupported claim. Kalshi and Polymarket US return oid
            # from the venue's own response to the POST, so there acceptance is evidenced.
            _runner = bool(res.get("sent_to_runner")) and not res.get("venue_order_id")
            _acc = "ORDER DISPATCHED - ACCEPTANCE NOT YET KNOWN" if _runner else "ORDER ACCEPTED"
            _why = ("handed to the home runner for placement; the venue has not answered yet and "
                    "no venue order id exists. This is NOT acceptance - the fill or status "
                    "message follows." if _runner else
                    "venue answered the order with id " + str(res.get("order_id") or "none")
                    + (". Acceptance is receipt only: this venue rewrites terms silently, so the "
                       "price and time-in-force are not confirmed by it" if book == "polymarket_us" else ""))
            _am = "\n".join(x for x in [
                (BM1_HEAD["working"] if p.get("source") == "bm1" else ""),
                f"{lane_tag(r)}{_acc} - {name}",
                ("\n".join(bm1_block(p, r, f"BOT ORDER {'SENT' if _runner else 'ACCEPTED'} - {name}"
                                     + (f" at {int(limit_am):+d} after fees" if limit_am is not None else "")))
                 if p.get("source") == "bm1" else ""),
                f"{p.get('sport') or ''} {p.get('game') or ''}".strip(),
                bet_text(r, lv.get("line"), limit_am) or (p.get("bet") or ""),
                _why,
                f"ID: {play_id(p)}",
            ] if x)
            if notify_once(p, _acc, res):
                tg(_am)
                push(f"{lane_tag(r)}{_acc} on {name}: " + (p.get("bet") or "")[:40], _am, mirror=False)
        except Exception as _ax:   # rule 8: a notifier cannot change an order outcome
            LOG.append(f"order-acceptance notice failed: {type(_ax).__name__}")
    if res.get("status") == "refused":
        # Nov 12 (Peter/Muse): THE CASE THAT COST TWO PLAYS TODAY. novig_place(), kalshi_place() and
        # pmus_place() each return "refused" strictly BEFORE their own POST - the EXEC_NOVIG_SUBMIT
        # hold is the first branch of novig_place() - so nothing reached the venue and the
        # write-ahead intent must not latch. "error" is deliberately NOT voided: it may have landed.
        void_intent(lv.get("client_id"), book, res.get("reason"),
                    key=p.get("play_key") or derive_key(p) or "")
    if res.get("status") == "refused" and refusal_first(r, res.get("reason")):
        # Nov 12 (Peter, Telegram audit): a refusal from the venue layer (Novig paused, preflight, thin depth)
        # used to be silent on every venue except ProphetX. One message per play and reason.
        try:
            tg_push("ORDER FAILED", lane_note(r, "ORDER FAILED - REFUSED BEFORE SUBMISSION", res, book,
                                               limit_am, extra=str(res.get("reason"))[:200]))
        except Exception as e:
            LOG.append(f"refusal notify failed: {e}")
    if res["status"] == "placed" and res.get("sent_to_runner"):
        _sn = lane_note(r, "SENT TO NOVIG (home PC)", res, book, limit_am,
                        extra=(("Fills what is there at this price or better now; the rest RESTS at this price until "
                                + (lambda t: t.astimezone(lm.ET).strftime("%-I:%M %p ET") if t else "its expiry")(
                                    iso_t(res.get("expires_utc")))
                                + (" (5 min before the start; Peter, Dec 10)" if res.get("bm1_take_gtt")
                                   else " (30 min before the start; Peter, Dec 10)") + ". The fill result follows.")
                               if res.get("take_gtt") else
                               "Fill-or-kill at this price or better; the fill result follows next run."))
        push("Novig order sent", _sn, mirror=False)   # Nov 11 (Peter): ntfy only, off Telegram
        out = dict(res, asked_stake=stake, limit=limit_am)
        out["journaled"] = journal_order(r, out, cid=lv.get("client_id"))   # Nov 11: durable row now
        return out
    if res["status"] == "placed":
        fs, ac = res.get("filled_stake") or 0, res.get("avg_cost")
        ap = lm.american(ac) if ac else None
        res["avg_price"] = ap
        if fs and ac:
            win = res.get("contracts", 0) * (1 - ac)
            _n, _h = lane_note(r, "FILLED", res, book, limit_am,
                               extra="Send STOP on ntfy to pause."), "FILLED"
        else:
            # Nov 19 (Peter, item 1). This branch is reached when no filled stake was read - which
            # is TWO states with opposite meanings, and the old message asserted the wrong one.
            # "NO FILL ... got nothing at this price or better" went out on 19 Nov for a Novig
            # order that had MATCHED $203.50 at 2.00x, because the fill READ had failed, not
            # because nothing traded. 0 of 29 Novig placements since 12 Nov have a fill read, so
            # this was the normal case, not an edge. NO FILL is now reserved for a venue-confirmed
            # cancel or expiry with zero matched quantity; an unread fill says so and says what to
            # do about it.
            # Nov 19 (Peter, safeguard 2): the read having SUCCEEDED is not enough - the quantity
            # it returned must be a reported zero. filled_stake None means nothing was reported,
            # which is UNKNOWN, not zero.
            if res.get("fills_read") and res.get("filled_stake") is not None:
                _n, _h = lane_note(r, "NO FILL", res, book, limit_am,
                                   extra="Venue confirms zero matched quantity at this price."), "NO FILL"
            else:
                _n, _h = lane_note(
                    r, "STATUS UNKNOWN - VERIFY", res, book, limit_am,
                    extra=("The venue fill read FAILED, so whether this matched is UNKNOWN.\n"
                           "This is NOT a no-fill - the order may be filled or resting. "
                           f"Check the {name} app before acting on it.")), "STATUS UNKNOWN"
        # Nov 12 (Peter: "no fill i dont need"): a confirmed NO FILL goes to neither channel; an
        # unreadable fill still does. Nov 19 (Peter, A): and only once per state transition.
        if (_h == "FILLED" or not res.get("fills_read")) and notify_once(p, _h, res):
            tg(_n)
            push(f"{_h}: " + bet_text(r, lv["line"], limit_am)[:60], _n, mirror=False)
    elif res["status"] == "error":
        _n = lane_note(r, "ORDER ERROR", res, book, limit_am,
                       extra=f"{res['reason'][:200]}\nRESULT UNKNOWN: the order may or may not exist at the venue. Check {name} before retrying.")
        tg(_n)
        push("LIVE ORDER ERROR: " + (p.get("bet") or "")[:50], _n, mirror=False)
    if res.get("status") == "placed" and not res.get("fills_read"):
        res["filled_stake"] = None   # unknown fill: the daily stop counts everything asked
    out = dict(res, asked_stake=stake, limit=limit_am)
    if out.get("status") == "placed":   # Nov 11: durable registry row NOW
        out["journaled"] = journal_order(r, out, cid=lv.get("client_id"))
    return out


# Oct 30 (Peter, after Muse's (a)/(b) answers): phase-1 goes live on the CODED rules AGREE, no wait for Muse.
# Muse is a veto: a DISAGREE on the play's key blocks any live order not yet sent. EXEC_RULES_LIVE=0 restores the gate.
RULES_LIVE = (os.environ.get("EXEC_RULES_LIVE") or "1").strip() != "0"
LIVEKEYS = set()   # play keys the bot already sent a live order or resting bid for (ledger registry + this run)
PRE_ALERTED = set()   # Nov 13 (Peter): plays already PRE-ANNOUNCED this run, so one play never alerts twice
REST_BOOKS = tuple(b.strip() for b in (os.environ.get("EXEC_REST_BOOKS") or "novig,kalshi").split(",") if b.strip())
REST_BEFORE_MIN = 30   # resting bids expire this long before the listed start
# Nov 13 (Peter): this run's identity on a resting submission claim. One per PROCESS, so a retry
# inside the same run re-claims its own key (claim_submission returns True for the same cid) while
# a CONCURRENT run loses it.
REST_CID = "rest-" + hashlib.sha1(f"{os.getpid()}|{time.time()}".encode()).hexdigest()[:12]
# Polymarket US resting: priced as a TAKER until the maker flag is PROVEN. participateDontInitiate
# is what earns the rebate, and this venue has already been caught accepting a field
# (goodTillTime) and silently discarding it - so until pmus_rest_order_test's pdi_test shows the
# flag surviving a read-back, pricing a bid on the rebate would be claiming money we may not get.
# Taker pricing is strictly conservative: it can only make us bid LESS aggressively. Peter flips
# EXEC_PMUS_REST_MAKER=1 once the verdict is in.
PMUS_REST_MAKER = (os.environ.get("EXEC_PMUS_REST_MAKER") or "").strip() == "1"
# Nov 18: this was a literal -0.0125, described as "the venue pays us to post". Both halves were
# wrong. The venue's published schedule grants NO maker rebate below $10MM of 30-day MAKER volume,
# and -0.0125 is better than its TOP tier (-0.0104) in any case - so this priced a resting bid on
# money that is not earned at our volume, which is the opposite of the conservative intent stated
# directly above. pmus_fee.maker() returns 0.0 until rebate eligibility is verified.
PMUS_MAKER_REBATE = pf.maker()


def rest_pre_alert(r, risk, expire, books):
    """PRE-SUBMISSION alert for a RESTING bid (Peter, Nov 13).

    THE DEFECT THIS CLOSES: live_play_alert() fires only inside
    `if r["verdict"] == "WOULD PLACE" and r["live"]["go"]`, while `if rest_wanted(r)` sits OUTSIDE
    that block. A play that never took the live-order branch could therefore place a resting bid
    with no prior notice - which is what happened at 14:06:01Z on Nov 13: a Board V3 bid of $215.78
    on Novig (Utah vs Houston, Over 218.5) announced only AFTER it was resting. A resting bid is
    money at the venue and STOP does not cancel it, so it must be announced before dispatch exactly
    as an immediate order is.

    ONE alert per play: if live_play_alert() already announced this play, the resting remainder is
    part of the same decision and is not announced again (item 3). The post-submission RESTING /
    PLACED / FILLED / REFUSED message is unchanged and still mandatory (item 4).

    A FAILURE IS REPORTED, NOT SWALLOWED (item 6): the send is best-effort because a notification
    must never block or alter an order, but any failure is written to LOG - which is printed in
    every run now - and to stdout, so a silent channel is visible rather than invisible."""
    p = r.get("play") or {}
    key = derive_key(p) or p.get("play_key") or ""
    if key and key in PRE_ALERTED:
        return False          # same play, already announced before the immediate order
    e, lv = r.get("entry") or {}, r.get("live") or {}
    af = e.get("price_after_fee")
    mtype = "total" if (" Over " in f" {p.get('bet') or ''} " or " Under " in f" {p.get('bet') or ''} ") else "spread"
    if p.get("source") == "bm1":
        books = tuple(b for b in (books or ()) if b == "novig")   # Dec 6: BM1 bids on Novig only
    body = "\n".join(x for x in [
        ("BOT IS BIDDING ON NOVIG - nothing for you to do." if p.get("source") == "bm1" else ""),
        ("\n".join(bm1_block(p, r, f"BID WORKING - Novig at {int(bm1_bid_am(p)):+d} (fair, never below the alert price)"))
         if p.get("source") == "bm1" and bm1_bid_am(p) is not None else ""),
        "RESTING BID - about to be submitted (not yet placed).",
        f"{p.get('sport') or ''} {p.get('game') or ''}".strip(),
        p.get("bet") or "",
        ("" if p.get("source") == "bm1" and bm1_bid_am(p) is not None else
         f"alert {int(af):+d} after fees" if af is not None else "alert price unknown"),
        (f"line {fmt_line(mtype, lv['line'])}" if lv.get("line") is not None else ""),
        f"venue(s): {', '.join(BOOK_NAME.get(b, b) for b in (books or ()))}" if books else "",
        (f"proposed stake ${float(risk):,.2f}" if risk else ""),
        ((f"rests until {expire.astimezone(lm.ET).strftime('%-I:%M %p')} ET, then re-posted at Pinnacle's current fair "
          f"(never below the alert price) "
          f"every {BM1_REST_TTL_MIN:.0f} min until {BM1_REST_STOP_MIN:.0f} min before the start while nothing fills"
          if p.get("source") == "bm1" else
          f"rests until {expire.astimezone(lm.ET).strftime('%-I:%M %p')} ET ({REST_BEFORE_MIN} min before the start)")
         if expire else ""),
        "STOP on ntfy does NOT cancel a resting bid: cancel in the venue's app.",
    ] if x)
    try:
        tg_push((f"{BM1_HEAD['working']}: BM1 bid on Novig, {(p.get('bet') or '').split(' (')[0][:50]}"
                 if p.get("source") == "bm1" else
                 f"{lane_tag(r)}RESTING BID (pre-submission): {(p.get('bet') or '')[:50]}"), body)
        if key:
            PRE_ALERTED.add(key)
        return True
    except Exception as ex:
        LOG.append(f"PRE-SUBMISSION ALERT FAILED (resting bid still proceeds): {str(ex)[:60]}")
        print(f"pre-submission resting alert FAILED: {str(ex)[:80]}", flush=True)
        return False


def rest_wanted(r):
    """ANY live lane's play where nothing filled at the alert number: no live book had it (price skip), or the
    fill-or-kill came back empty. Never for conflicts, duplicates, caps, holds or refusals.

    Nov 13 (Peter, docstring only): this said "a phase-1 play (Muse AGREE)". Both halves were stale.
    There is ONE call site and it is not lane-gated, and rest_bid() sizes with unit_for(lane), which
    only means anything if lanes other than Phase 1 reach it - Board v3 and R1 both rest at their
    own $200 unit. The line was true when Phase 1 was the only live lane and was never updated when
    the other two went live; Muse is no longer part of this project at all. Nothing about the
    behaviour changed here - the description was wrong, not the code.

    Naming, since the code uses both words: source "rules" IS Phase 1 IS Lane 1 (LANE_NAME maps it
    to "LANE 1"). One lane, two names."""
    lv = r.get("live")
    if not lv or not px_live.LIVE or not REST_BOOKS:
        return False
    # Nov 23 - Nov 27: DOGS used to return False here ("fills at the alert number now or not at
    # all"). Peter lifted the no-rest half of that rule on Nov 27: a Dogs play may now rest when
    # immediate execution is unavailable or a fill-or-kill comes back EMPTY. Everything else about
    # dogs_strict is untouched - no price tolerance, the alert line only, no Gmail lookup - and the
    # conditions below already deliver the rest of Peter's terms without a Dogs special case:
    #   * a REFUSAL never rests: the go-branch requires the order status to be "placed", and a
    #     refused order is not placed, so an unexplained venue rejection ends the play;
    #   * an EMPTY fill-or-kill rests the full unit; a PARTIAL rests only risk - filled, so take
    #     plus rest can never exceed the play's unit by arithmetic, before the ledger even looks;
    #   * the $300 combined cap across venues is the shared unit ledger, which rest_bid consults
    #     through _unit_ledger_guard on the resting leg as well as the take;
    #   * Novig and Kalshi only, PMUS resting blocked, strict venue revalidation, T-30 expiry and
    #     duplicate claims are all unchanged in rest_bid.
    if lv.get("go"):
        o = lv.get("order") or {}
        allo = [o] + list(lv.get("more") or [])
        # Dec 12 (Peter, 4:05 PM: "The bot should do this itself"): a BM1 take REFUSED BEFORE ANYTHING WAS SENT (no venue
        # call, no exposure - refuse_untransmitted / ledger_refusal mark it untransmitted) falls back to BM1's normal
        # Novig bid at bm1_bid_am (fair, never below the alert price). rest_bid makes its own claim through
        # _unit_ledger_guard and runs every gate again. A refusal from Novig itself carries no such mark and still
        # never rests; neither does anything after a leg was placed or errored.
        if (lv.get("lane") == "bm1" and o.get("status") == "refused" and o.get("untransmitted") is True
                and not any(x.get("status") in ("placed", "error") for x in (lv.get("more") or []))):
            return True
        if o.get("status") != "placed" or any(x.get("status") == "error" for x in allo):
            return False
        if lv.get("k12_v2") and not lv.get("k12_ttr"):
            return True   # Dec 11: 12K v2's REST half is its own leg - rested whatever the take half filled
        # Dec 12: take_then_rest falls through - nothing filled rests the full unit, a partial rests only the unfilled
        # part, and an unknown (runner) fill counts as filled, so it rests nothing (no duplicate exposure)
        if (o.get("fills_read") is True and not o.get("sent_to_runner") and not (o.get("filled_stake") or 0)
                and not any(_got(x) > 0 for x in (lv.get("more") or []))):
            return True   # nothing filled anywhere: rest the full unit
        rem = round(float(lv.get("risk") or 0) - sum(_got(x) for x in allo), 2)
        if rem >= MIN_TAKE - 0.01:   # Oct 31 (Peter): a partial fill rests a bid for the unfilled part
            lv["rest_risk"] = rem
            return True
        return False
    if r.get("books") is None:
        return False
    if lv.get("lane") == "12k" and lv.get("k12_rest_only") is True:   # Dec 12 rest-only switch (OFF by default)
        return r.get("verdict") == "WOULD PLACE" or (r.get("verdict") == "SKIP"
                                                     and str(r.get("reason") or "").startswith("price:"))
    if r.get("verdict") == "WOULD PLACE":
        # Dec 6: a BM1 re-post round or late trigger is a bid by rule (its branch sets bm1_rest_only and says why)
        return lv.get("why") == ["no live book has the alert number or better"] or (
            lv.get("lane") == "bm1" and lv.get("bm1_rest_only") is True and not lv.get("go"))
    return r.get("verdict") == "SKIP" and str(r.get("reason") or "").startswith("price:") and lv.get("why") == [r.get("reason")]


def novig_grid_floor(p, levels):
    """Oct 30 fix: Novig only accepts prices on its grid ('price is not on the submittable price grid' killed the
    Rockets/Mavs resting bid at 0.528). Snap DOWN (never a worse price than the alert) to the grid seen on the live
    book: 0.005 steps if every listed price sits on 0.005 and some are off 0.01, else whole cents (the safe default)."""
    pr = [round(float(lv.get("price")), 4) for lv in levels if lv.get("price") is not None]
    on = lambda v, st: abs(v / st - round(v / st)) < 1e-6
    step = 0.005 if pr and all(on(v, 0.005) for v in pr) and any(not on(v, 0.01) for v in pr) else 0.01
    return round(math.floor(p / step + 1e-9) * step, 3)


def novig_grid_snap(p, levels):
    """Dec 13: a BM1 take's limit snapped DOWN to Novig's price grid (see live_order_other). Same rule as the resting bid."""
    return novig_grid_floor(p, levels)


def pmus_rest_note(order_id, slug, expire, p, lane="rules"):
    """Record ONE Polymarket US resting bid so a later run can cancel it. Returns True if recorded.

    WHY A RECORD IS NEEDED AT ALL, when Kalshi and Novig need none: their expiries work. This
    venue accepts goodTillTime and then stores the order as TIME_IN_FORCE_DAY with goodTillTime
    null, so a bid left alone rests until the end of the day - straight through the start of the
    game. Peter's rule is that a resting bid comes off at T-30. Only an explicit cancel can do
    that here, and a cancel needs BOTH the order id and the marketSlug: the id-only route is
    rejected with code 3 (proven on a live order, run 42750863769).

    GMAIL IS THE REGISTRY, exactly as it is for bot_orders() and the watchdog. Nothing financial
    goes in the public repo, and a repo file would also race the workflows that push it. The
    subject prefix is matched exactly so nothing else is ever read as a resting record."""
    if not order_id or not slug:
        return False
    try:
        send(f"Bets PMUS REST: {(p.get('bet') or '')[:40]}",
             f"{p.get('sport')} {p.get('game')} | {p.get('bet')}\n"
             f"Resting on Polymarket US until T-30. This venue discards the expiry, so this bid is "
             f"cancelled explicitly by a later executor run.\n\n"
             f"PMUSREST {order_id} {slug} {int(expire.timestamp())} {lane or 'rules'}")
        return True
    except Exception as ex:
        print(f"PM US resting record FAILED ({str(ex)[:60]}) - the bid is unmanaged")
        return False


def pmus_rest_sweep(now):
    """Cancel every Polymarket US resting bid that has reached T-30. Counts only in the public log.

    Runs once per executor run. Reads the PMUSREST records out of Gmail, skips any already
    cancelled (a second token, so a cancel is never attempted twice), and for the rest cancels
    only those whose recorded expiry has passed.

    FAIL LOUD, NOT QUIET. A resting bid we cannot cancel is live money past the point Peter said
    it must be off the book, so a failed cancel sends a phone push rather than only printing. The
    cancel itself is verified by book_live.pmus_cancel, which reads the order back - a 2xx from
    this venue is not proof, as goodTillTime already showed.

    Inert while Polymarket US is not in REST_BOOKS: nothing writes PMUSREST records, so there is
    nothing to find."""
    if "polymarket_us" not in REST_BOOKS:
        return 0
    done = 0
    try:
        M = imap_open()
        try:
            since = (now - timedelta(days=2)).strftime("%d-%b-%Y")
            typ, data = M.uid("SEARCH", None, "SUBJECT", '"Bets PMUS REST:"', "SINCE", since)
            if typ != "OK":
                print("PM US sweep: could not read the resting records")
                return 0
            for uid in (data[0].split() if data and data[0] else []):
                typ, d = M.uid("FETCH", uid, "(RFC822)")
                if typ != "OK" or not d or not d[0]:
                    continue
                raw = d[0][1]
                # IMAP SUBJECT is a SUBSTRING match - that was the Oct 27 bug which read dry-run
                # mail as live. Re-check the prefix on the real header before trusting the body.
                subj = str(email.header.make_header(email.header.decode_header(
                    email.message_from_bytes(raw).get("Subject") or "")))
                if not subj.startswith("Bets PMUS REST:"):
                    continue
                body = body_text(raw)
                m = re.search(r"PMUSREST (\S+) (\S+) (\d+)(?:\s+(\S+))?", body or "")   # 4th group: lane (Nov 11; older records have none)
                if not m:
                    continue
                oid, slug, exp = m.group(1), m.group(2), int(m.group(3))
                rest_lane = m.group(4) or ""   # "" -> written before lanes were recorded
                if gsearch_strict(M, "pmusdone" + oid):
                    continue                      # already cancelled on an earlier run
                if now.timestamp() < exp:
                    continue                      # not yet at T-30
                res = book_live.pmus_cancel(oid, slug)
                ok = res.get("status") == "cancelled"
                send(f"Bets PMUS {'CANCELLED' if ok else 'CANCEL FAILED'}: {slug[:40]}",
                     f"Resting bid {oid} on {slug} reached T-30.\n"
                     f"{res.get('status')}: {res.get('state') or res.get('reason') or ''}\n\n"
                     f"pmusdone{oid}")
                # Nov 11 (Peter, notification reliability): submitted, partial, filled, rejected and
                # resting all reach Telegram already; a CANCEL only went to email, so the one order
                # state that silently frees exposure was the one Peter could not see on his phone.
                try:
                    tg_push(f"PM US {'CANCELLED' if ok else 'CANCEL FAILED'}",
                       f"[{LANE_NAME.get(rest_lane, 'LANE 1' if rest_lane in ('', 'rules') else rest_lane.upper())}] "
                       f"{'CANCELLED' if ok else 'CANCEL FAILED'} Polymarket US: resting bid on {slug[:40]} "
                       f"reached T-30.\n{res.get('status')}: {res.get('state') or res.get('reason') or ''}"
                       + ("" if ok else "\nIt rests until end of day - cancel it in the app."))
                except Exception:
                    pass   # notification must never change the cancel outcome
                # (Nov 12: the separate ntfy "PM US cancel FAILED" push is gone; tg_push above sends this same text to both)
                done += 1
        finally:
            imap_close(M)
    except Exception as ex:
        print(f"PM US sweep failed: {str(ex)[:60]}")
        return 0
    print(f"PM US resting sweep: {done} bid(s) at T-30 handled")   # counts only
    return done


# Nov 20 (Peter, PRIORITY 1): CROSS-VENUE COMMITTED RISK.
#
# CONFIRMED INCIDENT. New Mexico -7.5 was taken on ProphetX for $110 at 9:11 and then RESTED on
# Novig for the full unit at 9:12, filling $237.60 - $347.60 against a $234 intended stake, 49%
# over, both legs the same game, side and line.
#
# Why the existing guards did not stop it. Duplicate protection worked: the lane-stripped claim
# blocked a second run. rest_bid() reduces to a remainder only through r["live"]["rest_risk"],
# which is THIS run's live result - and this run's live leg was a Novig order REFUSED on a failed
# pre-order write, so there was no fill to subtract and it rested the whole unit. The ProphetX
# fill belonged to the earlier run, which had already completed and RELEASED its claim, so
# submission_held() saw nothing. The guard covers a claim still held; it cannot see a fill that
# finished.
#
# So the remainder must come from what is RECORDED against the play, across venues and across
# runs, not from one run's view of its own leg.
#
# FAIL CLOSED, deliberately. A leg counts at max(filled, asked): an order that was placed but
# whose fill is unknown reserves its full asked stake, because treating an unread fill as zero is
# the same error that produced the fabricated no-fills. Only a leg that demonstrably never
# reached the venue counts as nothing. If the store cannot be read at all, the caller refuses -
# an unknown exposure must never size a new order.
_NEVER_SUBMITTED = ("refused", "void", "dry")


def committed_risk(pkey, rows_=None, reconcile=False):
    """(risk_committed, why) for one lane-stripped play key, across every venue and run.

    why is None when the figure is trustworthy; a string when it is not, and then the caller must
    refuse rather than size against it.

    IDENTITY, checked against the real record shapes rather than assumed. The daily stop dedupes on
    the CLIENT id ("the money identity is the CLIENT ID when there is one"), but the projection
    that writes live_order / live_rest / live_more into the registry carries only
    status, reason, book, order_id, asked_stake, limit, filled_stake and avg_price / expires_utc -
    no client_id at all. Rows parsed from the Gmail ledger do carry one. So the client id is
    preferred where it exists and the ORDER id is what actually dedupes stored rows, which is the
    field those rows always carry for a leg that reached a venue. A placed leg with neither is
    unidentifiable, cannot be deduped, and refuses."""
    try:
        rows_ = registry.rows() if rows_ is None else rows_
    except Exception as ex:
        return None, f"order rows unreadable ({type(ex).__name__})"
    if rows_ is None:
        return None, "order rows unavailable"
    # Nov 20 (Peter, PR #9 review): a `seen` set skipped later records of the same order, so the
    # FIRST one encountered won. Rows do not arrive in any guaranteed order, so an intent row
    # recording $110 ahead of the confirmed row recording $238 would have undercounted exposure by
    # $128 - and undercounting is the direction that places money.
    #
    # Instead every record of one order is GROUPED and the group keeps its MAXIMUM. Grouping is by
    # any shared identity, not by one chosen field, because the two identities do not co-occur: the
    # stored projection carries order_id and no client_id, while a Gmail-parsed row carries the
    # client id, and a write-ahead intent may have a client id before the venue has issued an order
    # id. Keying on either field alone would split those records apart and count the same order
    # twice. So legs that share EITHER id are merged, and the result is order-independent.
    groups, by_id = [], {}          # groups[i] = [exposure, ...]; by_id maps an id to its group
    for row in rows_ or []:
        if not isinstance(row, dict):
            continue
        rkey = row.get("key") or ""
        if (lane_strip(rkey) or rkey) != pkey:
            continue
        legs = [row.get("live_order") or {}, row.get("live_rest") or {}]
        legs += [x or {} for x in (row.get("live_more") or [])]
        for lo in legs:
            if not lo:
                continue
            st = str(lo.get("status") or "").lower()
            if st in _NEVER_SUBMITTED:
                continue                      # never reached the venue: reserves nothing
            ids = {str(lo.get(k)) for k in ("client_id", "order_id") if lo.get(k)}
            if not ids:
                # A placed leg we cannot identify cannot be grouped, so it would either double
                # count or hide. Refuse instead of guessing.
                return None, "a recorded order leg carries no client or order id"
            asked, filled = lo.get("asked_stake"), lo.get("filled_stake")
            try:
                a = float(asked) if asked is not None else None
                f = float(filled) if filled is not None else None
            except (TypeError, ValueError):
                return None, "a recorded order leg carries an unreadable stake"
            if a is None and f is None:
                return None, "a recorded order leg carries no stake at all"
            # Nov 20 (Peter): float() accepts "nan" and "inf", and NaN is the dangerous one -
            # every comparison with it is False, so a NaN exposure would slide past a
            # `remaining <= 0` guard and reach the venue as a quantity. Reject anything that is
            # not a finite, non-negative number, here rather than downstream.
            for _v in (a, f):
                if _v is None:
                    continue
                if not math.isfinite(_v):
                    return None, "a recorded order leg carries a non-finite stake (NaN or inf)"
                if _v < 0:
                    return None, "a recorded order leg carries a negative stake"
            exposure = max(f or 0.0, a or 0.0)   # unknown fill reserves the full ask
            if reconcile:
                # Dec 6 (BM1 re-posts): the daily stop's own five rules (reconciled_amount, active since Nov 18) - a
                # Novig leg the runner's read proves ENDED counts its read fill, one still OPEN counts in full, and
                # anything unproven keeps the figure above. It can only ever count LESS than that figure when the
                # venue says so, never more.
                exposure = reconciled_amount(lo, exposure, lo is row.get("live_rest") or bool(lo.get("resting")))[0]
            hit = sorted({by_id[i] for i in ids if i in by_id})
            if not hit:
                gi = len(groups)
                groups.append(exposure)
            else:
                gi = hit[0]
                groups[gi] = max(groups[gi], exposure)
                for other in hit[1:]:            # this leg bridges two groups: merge them
                    groups[gi] = max(groups[gi], groups[other])
                    groups[other] = None
                    for k, v in list(by_id.items()):
                        if v == other:
                            by_id[k] = gi
            for i in ids:
                by_id[i] = gi
    total = sum(g for g in groups if g is not None)
    return round(total, 2), None


def rest_revalidate(r, book, line):
    """Maker-safe venue re-read before POSTING a resting bid. Peter, Nov 26 2026 (Task 2).

    rest_bid prices from r["books"] - the ladder evaluate() built earlier in the run. That is the
    SAME stale source revalidate() was added to fix for takes, and it is the one remaining path by
    which a stale feed reaches money: nothing re-reads the venue before a bid is posted.

    This is deliberately NOT revalidate(). A resting bid is a MAKER order: by definition there is no
    executable liquidity at its price, and that is the wanted case, not a fault. revalidate()'s
    depth-at-threshold and price-not-worse-than-the-gate tests are TAKER tests, and applying them
    here would refuse every valid resting bid - which is exactly what Peter ruled out.

      checked, all fail closed   venue unreadable; market missing or closed; the line moved off the
                                 alert's exact number; the identifiers we price from are gone
      deliberately NOT checked   executable depth at our price, and whether the market's current
                                 price beats our limit

    Returns (ok, why, fresh). `fresh` replaces the stale ladder so cost and size are computed from
    CURRENT grid levels. The LIMIT PRICE is never taken from here: it stays the alert's after-fee
    number, so this can refuse a post but can never move the price Peter is resting at."""
    rv = r.get("reval") or {}
    if not rv:
        return False, "no revalidation basis recorded - fail closed", None
    try:
        fresh = reread_book(book, line, rv)
    except Exception as ex:
        return False, f"{book}: re-read raised ({type(ex).__name__}) - fail closed", None
    if not fresh:
        # STRICT, by Peter's ruling of Nov 26: an UNVERIFIED resting order does not go. He accepts
        # the availability cost. A transient read failure therefore stops the bid, and that is the
        # intended behaviour, not a gap to be optimised away later.
        return False, f"{book}: market unreadable at order time - fail closed", None
    fl = fresh.get("line")
    if line is not None and fl is not None and float(fl) != float(line):
        return False, f"{book}: line moved {line} -> {fl} - no resting bid at a different number", None
    if book == "novig" and not (fresh.get("outcome_id") and fresh.get("buy_levels")):
        return False, "novig: outcome or grid missing at order time - fail closed", None
    if book == "kalshi" and len(fresh.get("kalshi_buy") or []) != 1:
        return False, "kalshi: market ambiguous at order time - fail closed", None
    return True, "", fresh


def _venue_line(x):
    """REPORTING ONLY (Dec 18). The venue's own line for a refusal message. Novig's reader (book_check) stores its
    chosen line as "novig_line", not "line", so a Novig refusal printed "has the game at None, not our -3" (Buffalo
    -3, run 50234345033, Novig had only -3.5/-2.5). Never used by a gate."""
    x = x or {}
    return x.get("line") if x.get("line") is not None else x.get("novig_line")


def rest_bid(r):
    """Rest ONE bid at the alert's after-fee number (no 2c extra) on the first REST_BOOKS book that lists the exact
    alert line: Kalshi (good-till-cancelled with an expiry) or Novig (GTT on the home PC). Same unit, cap, STOP and
    daily stop as live fills; the whole amount counts as risked until it expires or settles."""
    p, e, books = r["play"], r.get("entry") or {}, r.get("books") or {}
    if only_lane_why(r):      # Dec 24 (Peter): one lane only - no resting or replacement bid from any other
        return {"status": "refused", "reason": only_lane_why(r)}
    if k12_nhl_paper(r):      # Dec 17: 12K NHL is paper only - no resting or replacement bid
        return {"status": "refused", "reason": K12_NHL_PAPER_WHY}
    if l1_nba_unders_paper(r):   # Dec 18: Lane 1 NBA unders paused - no resting or replacement bid
        return {"status": "refused", "reason": L1_NBA_UNDERS_PAPER_WHY}
    if journal_latch_why():   # Nov 11: unknown exposure places nothing, resting bids included
        return {"status": "refused",
                "reason": f"order journal failed earlier this run ({journal_latch_why()}) - no further "
                          f"orders until the next run's registry read reconciles exposure"}
    if positions_block_why():   # Dec 17: resting bids, BM1 re-posts and partial-fill remainders included
        return {"status": "refused", "reason": positions_block_why()}
    try:
        st = datetime.fromisoformat(str(p.get("start_utc")).replace("Z", "+00:00"))
    except Exception:
        return {"status": "refused", "reason": "no start time"}
    _lv_in = r.get("live") or {}
    _bm1 = _lv_in.get("lane") == "bm1"
    _round = int(_lv_in.get("bm1_round") or 0) if _bm1 else 0
    if _bm1:
        # Dec 6 (Peter): a BM1 bid lives 10 minutes, never past 5 minutes before the start, and is re-posted at the
        # current fair by bm1_reposts. A bid that cannot live Novig's 5 minutes inside that window is not posted.
        _nw = datetime.now(timezone.utc)
        expire = min(_nw + timedelta(minutes=BM1_REST_TTL_MIN), st - timedelta(minutes=BM1_REST_STOP_MIN))
        secs = (expire - _nw).total_seconds()
        if secs < BM1_REST_MIN_LIFE_S:
            return {"status": "refused", "reason": f"under {BM1_MIN_LEAD_MIN:.0f} min to the start: no BM1 bid "
                                                   f"(5 min of life, ending 5 min before the start)"}
    else:
        expire = st - timedelta(minutes=REST_BEFORE_MIN)
        secs = (expire - datetime.now(timezone.utc)).total_seconds()
        if secs < 600:
            return {"status": "refused", "reason": "under 40 min to the start: no resting bid"}
    af = e.get("price_after_fee")
    if _bm1 and bm1_bid_am(p) is not None:
        af = bm1_bid_am(p)   # Dec 7 (Peter: "Fair, never below alert") - the better of current fair and the alert price
    if af is None:
        return {"status": "refused", "reason": "alert after-fee price unknown (fail closed)"}
    p_star = american_to_prob(int(af))
    _k12_c = (K12_V2_NFL_BID_CENTS if (_lv_in.get("lane") == "12k" and _lv_in.get("k12_v2")
                                     and k12_league(p) == "NFL") else 0)
    if _k12_c:   # Dec 12 (Peter: "Give nfl 1 cent"): the bid itself goes 1c worse than fair; sizing below stays at fair
        p_star = min(0.99, p_star + _k12_c / 100.0)
    _rb_unit = (float(_lv_in.get("unit")) if _lv_in.get("k12_v2") and _lv_in.get("unit")
                else live_unit(r.get("live"), (r.get("live") or {}).get("lane")))   # the SAME unit the stake is sized from
    risk, _ = live_stake(int(af), _rb_unit)
    _unit_risk = risk            # the INTENDED total for one unit, before any remainder trim.
    # Nov 20 (Peter caught this in review): the cross-venue remainder below must be measured from
    # THIS figure, not from the already-trimmed `risk`. rest_risk is itself intended-minus-filled,
    # so subtracting committed risk from it again removes the same fill twice: intended $234 with
    # $110 filled gives rest_risk $124, and $124 - $110 would have rested $14 instead of $124.
    # The two constraints are both CEILINGS on the same intended total, so they combine with min().
    if (r.get("live") or {}).get("rest_risk"):   # Oct 31: only the unfilled part of a partial fill
        # Nov 20 (Peter): validate before using it. min(234.0, nan) returns 234.0 - every
        # comparison with NaN is False, so a NaN remainder is not an error here, it is SILENTLY
        # IGNORED and the full unit rests. That is the no-op that looks like success. A remainder
        # we cannot read must stop the bid, not vanish from it.
        try:
            _rr = float(r["live"]["rest_risk"])
        except (TypeError, ValueError):
            return {"status": "refused",
                    "reason": "the partial-fill remainder is unreadable (fail closed)"}
        if not (math.isfinite(_rr) and _rr >= 0):
            return {"status": "refused",
                    "reason": f"the partial-fill remainder is not a finite non-negative number "
                              f"({_rr!r}) - fail closed"}
        risk = min(risk, _rr)
    g_ok, g_why = live_guards()
    if not g_ok:
        return {"status": "refused", "reason": g_why}
    # Nov 13 (Peter): announce BEFORE dispatch. Placed here deliberately - after every refusal that
    # is decidable without touching a venue (journal latch, start time, the 40-minute floor, unknown
    # price, live guards), so a bid that never goes out is never announced, and before the venue
    # loop below, so one that does go out is always announced first.
    # ---------------------------------------------------------------- Nov 13 (Peter): ATOMIC CLAIM
    # PROVEN RACE, before this existed: two overlapping runs on the same resting-only play both
    # reached here. Neither had written a registry order, so LIVEKEYS was empty in both,
    # rest_wanted() returned True in both, and rest_bid() made no registry call at all across its
    # 117 lines - so BOTH posted. One play, two resting bids, double exposure.
    #
    # The claim uses a SEPARATE "|rest" key (requirement 2): in the legitimate TAKE + POST sequence
    # this same run already holds the immediate claim, and reusing that key would make a run block
    # its own remainder.
    #
    # But a separate key ALONE would permit a worse failure (requirement 4): run B posts the full
    # unit on "<key>|rest" while run A takes part of the stake on "<key>" - two claims, no conflict,
    # combined exposure ABOVE the intended stake. So the immediate claim is READ first, and a
    # resting bid refuses while someone else holds it, because that run's fill is unknown and the
    # remainder cannot be computed from it.
    _pkey = lane_strip(p.get("play_key") or "") or derive_key(p) or str(p.get("play_key") or "")
    if not _pkey:
        return {"status": "refused", "reason": "no play key to claim a resting bid against (fail closed)"}
    if not registry.enabled():
        return {"status": "refused",
                "reason": "no durable store for the resting submission claim - without it two "
                          "overlapping runs could both post this bid (fail closed)"}
    # Dec 6: a BM1 re-post round claims its OWN key - "<key>|rest|r<n>" - so round n can go up once and only once,
    # and the first bid's "<key>|rest" claim (held for good once placed) does not block it.
    _rkey, _ourcid = _pkey + "|rest" + (f"|r{_round}" if _round else ""), str((r.get("live") or {}).get("client_id")
                                          or ((r.get("live") or {}).get("order") or {}).get("client_id") or "")
    try:
        _held = registry.submission_held(_pkey)
    except Exception as _ex:
        return {"status": "refused", "reason": f"submission claims unreadable ({str(_ex)[:60]}) - fail closed"}
    if _held and _held.get("cid") and _held.get("cid") != _ourcid:
        return {"status": "refused",
                "reason": "another run holds the immediate submission claim for this play; its fill "
                          "is unknown, so resting the unit could exceed the intended stake"}
    try:
        if not registry.claim_submission(_rkey, REST_CID):
            return {"status": "refused", "reason": "another run is already posting this resting bid"}
    except Exception as _ex:
        return {"status": "refused", "reason": f"no durable resting claim ({str(_ex)[:60]}) - no submission"}
    # The claim is held from here, so this computation and the order that follows it are the only
    # pair in flight for this play: another run refuses above rather than racing this remainder.
    # Nov 29 (Peter: "why didn't the rest of the Jets go to Novig?"). A ProphetX take that filled
    # part of the unit kept its FULL asked stake in the shared ledger unless live_remainder ran -
    # _remainder_settle_first was only ever called there. When the remainder goes to a resting bid
    # instead, the ledger still showed 1.0u used and the rest was refused. Settle it here by the same
    # function, on the same READ fill (fills_read True), so both remainder paths agree. Fails safe:
    # if it cannot be recorded the leg keeps its full hold and the bid is refused, as before.
    try:
        _lv0 = r.get("live") or {}
        _remainder_settle_first(_lv0, _lv0.get("order") or {})
    except Exception:
        pass
    # Dec 6: BM1 counts an ENDED Novig bid at its read fill (reconcile); every other lane's call is unchanged.
    _committed, _cwhy = committed_risk(_pkey) if not _bm1 else committed_risk(_pkey, reconcile=True)
    if _cwhy:
        registry.release_submission(_rkey, REST_CID)
        return {"status": "refused",
                "reason": f"cross-venue committed risk could not be established ({_cwhy}) - "
                          f"resting a unit could exceed the intended stake (fail closed)"}
    # Nothing non-finite or negative may reach a venue. Checked on the inputs AND on the computed
    # remainder, because an arithmetic result can be non-finite even when both inputs are fine.
    if not (math.isfinite(_committed) and _committed >= 0):
        registry.release_submission(_rkey, REST_CID)
        return {"status": "refused",
                "reason": "committed risk is not a finite non-negative number (fail closed)"}
    if not (math.isfinite(_unit_risk) and _unit_risk > 0):
        registry.release_submission(_rkey, REST_CID)
        return {"status": "refused",
                "reason": "the intended unit stake is not a finite positive number (fail closed)"}
    _allowed = round(_unit_risk - _committed, 2)      # ceiling from the UNTRIMMED intended total
    # Defence in depth: with both inputs validated above this cannot currently trigger, and no
    # test can reach it. It stays because the requirement is that no non-finite remainder ever
    # reaches a venue, and a future change to either input must not be able to slip past.
    if not math.isfinite(_allowed):
        registry.release_submission(_rkey, REST_CID)
        return {"status": "refused",
                "reason": "the remaining allowable risk is not a finite number (fail closed)"}
    if _allowed <= 0:
        registry.release_submission(_rkey, REST_CID)
        return {"status": "refused",
                "reason": f"${_committed:,.2f} already committed on this play across venues, at or "
                          f"above the ${_unit_risk:,.2f} intended stake - nothing left to rest"}
    if _allowed < risk:                               # a ceiling, never a second subtraction
        risk = _allowed
        # Dec 10: LOG is the PUBLIC Actions log - counts only, no dollar figures (CLAUDE.md).
        LOG.append("resting bid trimmed: stake already committed on this play across venues "
                   "leaves less than the intended stake")
    # The last gate before any venue is touched. Also unreachable today - every input to `risk`
    # is validated above - and also kept deliberately: this is the single line that guarantees
    # what reaches novig_place is a finite positive number, whatever future path sets `risk`.
    if not (math.isfinite(risk) and risk > 0):
        registry.release_submission(_rkey, REST_CID)
        return {"status": "refused",
                "reason": f"resting stake is not a finite positive number ({risk!r}) - fail closed"}
    # ---------------------------------------------------------------- Nov 27: LANE CAPS ON THE RESTING PATH
    # Peter, 27 Nov: "Complete resting-path risk enforcement across all applicable lanes."
    #
    # MEASURED: board_gate, r1_gate, ncs_gate and dogs_gate are each called at exactly ONE site, and
    # every one of those sites sits inside `if not why and r["verdict"] == "WOULD PLACE" and r.get("lc")`
    # - the TAKE branch, which requires a live candidate. rest_bid() is called from a different place
    # entirely, so no lane gate had ever been asked about a resting bid. executor.py's own note at the
    # top of rest_wanted says it plainly: "There is ONE call site and it is not lane-gated."
    #
    # What that dropped, per lane, on every resting bid: the daily risk cap, the maximum plays, and -
    # because the kill check is the gate's first question - the kill bar. BOARD V4 is live and does post
    # resting bids under Peter's 11 Nov pilot rules, so its $2,000 cap and 10-play maximum were not
    # binding there. The audit found no actual breach (peak day $225.77 of $2,000), but an unenforced
    # control is not a safe control.
    #
    # Checked HERE, after every ceiling has been applied, so the gate sees the amount that will actually
    # be posted rather than the untrimmed unit, and before rest_pre_alert so a refusal is silent rather
    # than announcing a bid that never goes out.
    #
    # FAIL CLOSED ON AN UNPROVEN LANE. The lane comes from registry.row_lane(), the repo's existing
    # resolver, rather than a second rule written here: it honours a lane prefix on the play key AND the
    # play's `source`, and returns None when the two disagree ("prove nothing") or when the source is
    # unknown. Writing a fresh `p["source"]` check instead looked simpler and was wrong - the play dict
    # does not always carry `source` (test_cross_venue_rest's play carries only play_key), so a source-only
    # read would have refused legitimate bids. One resolver, so this cannot drift from the daily stop's
    # own lane attribution.
    #
    # An unresolved lane is REFUSED, not waved through: CLAUDE.md's "a name that has no branch is silently
    # dropped - check the caller, not just the list" is exactly how a future lane would inherit no cap.
    # NCS resolves to None today because registry.LANE_PREFIX has no "ncs" entry - that is the deferred
    # integration work Peter held on 27 Nov, and until it lands an NCS resting bid refuses here. NCS is
    # switched off, so this blocks nothing that is running.
    #
    # "rules" (Lane 1) maps to None deliberately: it has no lane-specific cap by design, only the
    # per-order guard and the $3,000 global stop, both of which already apply to a resting bid.
    #
    # row_lane is imported from the module directly, NOT read off `registry`. It is pure logic - no
    # store, no network - and tests swap `ex.registry` for a stub to control claims and rows. Routing
    # pure logic through that stub would mean every present and future test had to reimplement lane
    # resolution to keep this gate working, which is how a gate ends up tested against a copy of itself.
    # Store operations below still go through `registry` so tests keep their control of them.
    from registry import row_lane as _row_lane
    _REST_LANE_GATES = {"rules": None, "board": board_gate, "r1": r1_gate, "dogs": dogs_gate,
                        "12k": k12_gate, "bm1": bm1_gate}
    _lane = _row_lane({"key": (p or {}).get("play_key") or _pkey,
                       "source": (p or {}).get("source")})
    if _lane not in _REST_LANE_GATES:
        registry.release_submission(_rkey, REST_CID)
        return {"status": "refused",
                "reason": f"resting bid whose lane could not be proven ({_lane!r}) - no lane cap could "
                          f"be applied, so nothing is posted (fail closed)"}
    _lgate = _REST_LANE_GATES[_lane]
    if _lgate is not None:
        _lok, _lwhy = (_lgate(risk, derive_key(p) or (p or {}).get("play_key"), k12_league(p)) if _lgate is k12_gate
                       else _lgate(risk, derive_key(p) or (p or {}).get("play_key")))   # Dec 12: 12K caps are per league
        if not _lok:
            registry.release_submission(_rkey, REST_CID)
            return {"status": "refused", "reason": _lwhy}
    if not _round:
        rest_pre_alert(r, risk, expire, REST_BOOKS)
    else:
        LOG.append(f"BM1 re-post round {_round}: posting at the current fair (not announced - the first bid was)")
    why_not = []
    _rb_grant = None
    _novig_only = (r.get("live") or {}).get("lane") == "bm1"   # Dec 6 (Peter): BM1 rests on Novig only
    for b in REST_BOOKS:
        if _novig_only and b != "novig":
            # "I want Novig to bid on the rest at fair or better if not filled." Skipped inside the loop, not by a
            # new exit, so every claim/release site stays exactly where the rest tests pin it; if Novig is not in
            # EXEC_REST_BOOKS the loop ends in the existing all-refused exit, which releases the claim.
            why_not.append(f"{BOOK_NAME.get(b, b)}: BM1 rests on Novig only")
            continue
        x = books.get(b) or {}
        # Dec 12 FIX (Peter: "Fix it asap" - a 12K Las Vegas -3 alert rested on Kalshi's "wins by over 3.5" = -3.5).
        # The re-read below used to run at the VENUE'S line, x["line"], so a venue that only had -3.5 was re-read at
        # -3.5, the re-read called that the exact line, and the exact-line gate further down passed a bet on a WORSE
        # number. Two checks now, both against the ALERT's line: the ladder must already be at the alert line, and
        # the re-read runs at the alert line, so its own line-moved test refuses any other number.
        _al_line = e.get("line") if e.get("line") is not None else (x.get("alert_line") if x else None)
        if x and x.get("status") == "ok" and not x.get("exact_line"):
            why_not.append(f"{BOOK_NAME.get(b, b)}: has the game at {_venue_line(x)}, not our {x.get('alert_line')} "
                           f"- no resting bid at a different number")
            continue
        # Nov 26 (Task 2): re-read THIS venue before posting. Maker-safe - no depth test - so a
        # legitimate resting bid is never refused for lack of executable liquidity.
        if x:
            _rok, _rwhy, _fresh = rest_revalidate(r, b, _al_line if _al_line is not None else x.get("line"))
            if not _rok:
                why_not.append(_rwhy)
                continue
            x = _fresh           # priced from the CURRENT grid; a failed verification never gets here
        # Nov 18 (Peter: "There is a game on both"). This merged TWO failures with opposite remedies
        # into one string, "no exact-line market": the venue having no priced market at all, and the
        # venue having the game at a DIFFERENT line. The first is a matching or listing problem; the
        # second is just the market being elsewhere and tells us where. Peter read the merged message
        # and correctly objected that the game WAS on both venues - and the message could not settle
        # it, which is CLAUDE.md's board_clv_check lesson repeating. Reporting only; the gate itself
        # is unchanged and still requires an ok status AND our exact line.
        _nm = BOOK_NAME.get(b, b)
        if x.get("status") != "ok":
            why_not.append(f"{_nm}: {str(x.get('status') or 'no market').replace('_', ' ')[:48]}")
            continue
        if not x.get("exact_line"):
            _bl, _al = _venue_line(x), x.get("alert_line")
            why_not.append(f"{_nm}: has the game at {_bl}, not our {_al}"
                           if _bl is not None else f"{_nm}: line unreadable (ours {_al})")
            continue
        # Reserved only once we have a priced, exact-line market on this venue: a venue we screen
        # out above must not consume the play's unit.
        if _rb_grant is None:
            # The computed resting stake (after BOTH ceilings), the alert's approved fee-adjusted
            # price, and this lane's own unit - never lv's absent take values. See the guard.
            # Nov 27 (Peter, fix 5): "Fix resting-claim recovery without releasing any potentially
            # exposed order."
            #
            # MEASURED: every refusal in this function releases the |rest claim, but an EXCEPTION
            # released nothing. The shared unit ledger does not refuse by returning - this guard
            # RAISES (ReservationRefused when the play's unit is already spent, RuntimeError on an
            # unreadable store) - so such a play escaped rest_bid with the claim still held, and
            # registry.claim_submission has deliberately no staleness expiry, so every later run
            # refused with "another run is already posting this resting bid" - permanently, for a
            # bid that was never placed.
            #
            # Caught HERE and nowhere wider, because this is the one point that can raise while
            # NOTHING is exposed: the guard runs before this venue's place() call, and a previous
            # iteration that had placed would already have returned. So a release here cannot
            # release a potentially exposed order. An exception from place() itself, or anywhere
            # after it, is deliberately left to propagate with the claim HELD - the order may exist,
            # and an unknown outcome must keep blocking retries until it is reconciled.
            try:
                _rb_grant = _unit_ledger_guard(r, "rest_bid", b, stake=risk, shown=int(af),
                                               unit=_rb_unit)
            except Exception as _lex:
                # NO release here. test_rest_concurrency enforces, correctly, that a release may
                # only sit where non-submission is PROVEN - before the pre-alert, or at the
                # all-refused exit - and never between them. Reaching that exit IS the proof, since
                # a placed or error result returns above and keeps the claim. So this records the
                # refusal and BREAKS to that exit, which releases the claim on the one proven path
                # instead of adding a second, unproven one. Reusing it also means a future change to
                # the release rule has one site to change, not two.
                why_not.append(f"{BOOK_NAME.get(b, b)}: shared unit ledger refused "
                               f"({type(_lex).__name__}: {str(_lex)[:90]})")
                LOG.append(f"resting bid: ledger refused before any venue call "
                           f"({type(_lex).__name__}) - claim released at the all-refused exit")
                break
            _unit_ledger_consume(_rb_grant, risk)
        if b == "kalshi":
            kb = x.get("kalshi_buy") or []
            c = book_live.kalshi_cost_for(p_star, bc.TAKER_COEF["kalshi"])
            if len(kb) != 1 or not c:
                why_not.append("Kalshi: market ambiguous")
                continue
            n = int(risk // c)
            if n * c < MIN_TAKE - 0.01:   # Nov 13: the POST floor matches the TAKE floor
                why_not.append(f"Kalshi: under ${MIN_TAKE:.0f}")
                continue
            res = book_live.kalshi_place(kb[0]["ticker"], kb[0]["buy"], c, n, f"{p.get('sport')} {p.get('game')} | {p.get('bet')}",
                                         int(expire.timestamp()))
        elif b == "novig":
            if not x.get("outcome_id"):
                why_not.append("Novig: outcome unknown")
                continue
            c = novig_grid_floor(p_star, x.get("buy_levels") or [])
            q = int(risk // c * 100)
            res = book_live.novig_place(x["outcome_id"], c, q, f"{p.get('sport')} {p.get('game')} | {p.get('bet')}",
                                        int(secs * 1000), derive_key(p) or "")
        elif b == "polymarket_us":
            # BLOCKED, Peter, Nov 27. Polymarket US cannot expire a resting order. The venue accepts
            # tif TIME_IN_FORCE_GOOD_TILL_TIME with goodTillTime and then silently stores
            # TIME_IN_FORCE_DAY with goodTillTime null (order DMGX8V5G13ZD; it normalises
            # FILL_OR_KILL to IMMEDIATE_OR_CANCEL the same way), so the expiry we send is decoration.
            # The only exit is pmus_rest_sweep cancelling at T-30, which runs ONLY while the bot runs
            # - a bot outage leaves the bid resting with nothing to pull it, and STOP does not cancel
            # a resting bid either. Kalshi (absolute timestamp) and Novig (duration) are genuinely
            # venue-enforced; this venue is the only one that is not.
            #
            # It was already off by default - REST_BOOKS is "novig,kalshi" - but only by a variable
            # being unset, so adding polymarket_us to EXEC_REST_BOOKS would have silently created
            # un-expirable exposure. This makes the refusal explicit instead of incidental.
            # The TAKE path is untouched: takes do not come through REST_BOOKS.
            why_not.append("Polymarket US: resting BLOCKED - the venue cannot enforce an expiry "
                           "(tif is rewritten to DAY) and cancellation needs the bot alive")
            continue
            # Nov 10. Until now this fell through to the `else: continue` below, which meant
            # putting polymarket_us in REST_BOOKS placed NOTHING and said nothing - the worst
            # failure available, because it looks like success. Resting and cancelling are both
            # proven on this venue now (variant B rests; POST /v1/order/{id}/cancel + marketSlug
            # cancels and reads back ORDER_STATE_CANCELED), so the branch can exist.
            if not x.get("market_slug") or x.get("long_side") is None:
                why_not.append("Polymarket US: market unknown")
                continue
            # The fee coefficient comes from the BOOKS ENTRY, not a constant. book_check.TAKER_COEF
            # carries 'polymarket': 0.03 while the entry is built with the corrected 0.06, and
            # picking the wrong one silently mis-prices every bid. taker_fee_coef is whatever this
            # entry was actually scored with.
            # Nov 18: the fallback was a literal 0.06 - a SEVENTH copy of the coefficient, in a live
            # order-pricing path, and below every published tier. An entry that carried no
            # taker_fee_coef therefore priced a real resting bid as though the fee were 0.06, bidding
            # more aggressively than the venue's actual schedule allows. pmus_fee.taker() is the one
            # source of truth; the entry's own value still wins when it has one, because that is what
            # the entry was actually scored with.
            coef = PMUS_MAKER_REBATE if PMUS_REST_MAKER else (x.get("taker_fee_coef") or pf.taker())
            c = book_live.kalshi_cost_for(p_star, coef)   # same solver; verified for a negative coef
            if not c:
                why_not.append("Polymarket US: no price clears the alert number")
                continue
            n = int(risk // c)
            if n * c < MIN_TAKE - 0.01:   # Nov 13: the POST floor matches the TAKE floor
                why_not.append(f"Polymarket US: under ${MIN_TAKE:.0f}")
                continue
            res = book_live.pmus_place(x["market_slug"], bool(x["long_side"]), c, n,
                                       f"{p.get('sport')} {p.get('game')} | {p.get('bet')}",
                                       int(expire.timestamp()))
            # THE EXPIRY IS NOT AN EXIT HERE. The venue stores the order as TIME_IN_FORCE_DAY with
            # goodTillTime null, so this bid does NOT come off by itself at T-30 the way Kalshi's
            # and Novig's do. pmus_rest_note below records the id AND the slug (cancelling by id
            # alone is rejected with code 3), and pmus_rest_sweep cancels it on a later run. If
            # that record is not written the bid is unmanaged, so a failure to record is reported.
            if isinstance(res, dict) and res.get("status") == "placed":
                res["rest_recorded"] = pmus_rest_note(res.get("order_id"), x["market_slug"], expire, p,
                                                      lane_of(r))
        else:
            continue
        # Nov 18 (Peter: "why is kalshi getting resting bids, I thought novig was 1st choice").
        # REST_BOOKS is ordered novig,kalshi and the bid goes to the FIRST book that clears its
        # gates - so Kalshi winning means Novig was skipped. The reason was recorded in why_not,
        # which is only RETURNED on the path where no book takes the bid at all (see the refused
        # return at the end of this function). When a later book succeeded, the earlier skips were
        # recorded nowhere, so the notification could not answer the question and neither could I
        # without reading the code. Carried on the result now.
        res = dict(res, book=b, limit=lm.american(c), asked_stake=round(risk, 2),
                   expires_utc=expire.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   passed_over="; ".join(why_not) or None)
        if _bm1:
            res["bm1_round"] = _round
        if res.get("status") == "placed":   # Nov 11: durable row NOW; a resting bid outlives the run
            res["journaled"] = journal_order(r, res, is_rest=True, cid=(r.get("live") or {}).get("client_id"))
        name = BOOK_NAME.get(b, b)
        when = expire.astimezone(lm.ET).strftime("%I:%M %p ET")
        if res["status"] == "placed":
            got = res.get("filled_stake") or 0
            # Nov 18: name the books ahead of this one that were passed over, and why. Novig is
            # first in REST_BOOKS, so a Kalshi bid means Novig had no exact-line market or no
            # resolved outcome - and until now that was invisible, which read as a routing change.
            _po = (f"\nPassed over: {res.get('passed_over')}" if res.get("passed_over")
                   else f"\n{name} is first in the resting order, so nothing was passed over.")
            _rb = (f"{lane_tag(r)}RESTING BID {name}: {p.get('bet')} at {lm.american(c):+d} "
                   + (f"(Pinnacle fair {int(af):+d} less {_k12_c}c), " if _k12_c else f"(= the alert's {int(af):+d} after fees), ")
                   + f"${risk:,.2f}" + (f"; ${got:,.2f} filled right away" if got else "") + f". Cancels itself at {when}."
                   + (f" Re-posted at Pinnacle's current fair every {BM1_REST_TTL_MIN:.0f} min until {BM1_REST_STOP_MIN:.0f} min "
                      f"before the start while nothing fills." if _bm1 else "") + "\n"
                   f"{p.get('sport')} {p.get('game')}{_po}\n"
                   f"STOP on ntfy does NOT cancel it: cancel in the {name} app if needed.")
            if _round:
                # Dec 6: a re-post is the same bid at the new fair - the phone heard about it at the first round, and a
                # fill on any round reports through novig_reports as always. Counts only here (public log).
                LOG.append(f"BM1 re-post round {_round} resting on {name}")
            else:
                tg(_rb)
                # Nov 12 (Peter: "just tell me that resting bid went out ... and where"): ntfy too, same text, venue in the head
                push(f"RESTING BID OUT on {name}: " + (p.get("bet") or "")[:40], _rb, mirror=False)
        elif res["status"] == "error":
            _re = f"{lane_tag(r)}RESTING BID ERROR {name}: {(p.get('bet') or '')[:60]}\n{res['reason'][:200]}\nCheck {name} before retrying."
            tg(_re)
            push(f"RESTING BID ERROR on {name}", _re, mirror=False)
        if res["status"] == "refused":   # Oct 30: a clean refusal falls through to the next book (Novig first, else Kalshi)
            why_not.append(f"{name}: {res.get('reason')}")
            continue
        return res
    # EVERY book refused, so no venue received an order - a placed or error result returns above and
    # KEEPS the claim. book_live returns "error" for an unknown dispatch ("it may or may not have
    # reached Novig ... the claim stays held"), so reaching this line is positive proof of
    # non-submission, which is the only condition on which requirement 5 permits a release.
    try:
        registry.release_submission(_rkey, REST_CID)
    except Exception as _ex:
        LOG.append(f"resting claim not released ({str(_ex)[:40]}) - it stays held, next run refuses")
    _why = "; ".join(why_not) or "no resting book"
    if _round:
        # Dec 6: a re-post round that no venue took (the Novig line moved, the market closed) is retried next pass while
        # the window is open. Nothing was announced for it, so there is nothing to retract on the phone.
        LOG.append(f"BM1 re-post round {_round} not placed: {len(why_not)} venue refusal(s)")   # counts only: public log
        return {"status": "refused", "reason": _why}
    # Nov 18 (Peter: "I don't see resting bid ... nothing on either"). rest_pre_alert() announces
    # "about to be submitted" and the two SUBMITTED outcomes above each push - but this path, where
    # every book refuses, pushed NOTHING. So a bid that never went out ended in silence after being
    # announced, and the only way to learn it had not been placed was to open both venue apps and
    # find nothing. rest_pre_alert's own docstring calls the post-submission message mandatory
    # (item 4); the refused case was the one branch that did not honour it. Reporting only - no
    # order, gate, claim or stake changes, and the refusal reason was already being returned to the
    # caller and into the ledger email.
    try:
        _rn = (f"{lane_tag(r)}RESTING BID NOT PLACED: {(p.get('bet') or '')[:60]}\n"
               f"{p.get('sport') or ''} {p.get('game') or ''}\n"
               f"No venue took it, so NOTHING is resting and no money is at the venue.\n"
               f"why: {_why[:300]}")
        tg(_rn)
        push("RESTING BID NOT PLACED: " + (p.get("bet") or "")[:40], _rn, mirror=False)
    except Exception as _ex:
        LOG.append(f"RESTING-NOT-PLACED ALERT FAILED: {str(_ex)[:60]}")
        print(f"resting not-placed alert FAILED: {str(_ex)[:80]}", flush=True)
    return {"status": "refused", "reason": _why}


def sent_tokens(M, toks, days=None):
    """Which of these record tokens already appear in a sent report, in ONE bounded search per 20.

    The "token email is the record" pattern is how both fill reporters avoid reporting the same fill
    twice. Each of them used to run one UNBOUNDED gsearch_strict PER RECORD - up to 30 serial
    X-GM-RAW scans of the whole mailbox in novig_reports (67.4s) and one per resting order in
    kalshi_rest_reports. Same defect as read_manual and already_handled.

    FAILS CLOSED like gsearch_strict: a failed search or fetch RAISES, because a reporter that
    answers "not yet reported" when it cannot see would message Peter about the same fill again."""
    toks = sorted({t for t in toks if t})
    if not toks:
        return set()
    out, seen_uids = set(), set()
    for i in range(0, len(toks), 20):
        q = f"newer_than:{days or HANDLED_DAYS}d (" + " OR ".join(toks[i:i + 20]) + ")"
        with perf("sent_tokens: search"):
            typ, data = M.uid("SEARCH", "X-GM-RAW", '"' + q + '"')
        if typ != "OK":
            raise RuntimeError("Gmail search failed")
        # Nov 11: novig fill reports measured 160.8s with a 0.2s snapshot read, so the cost is here
        # - but whether it is the SEARCH or the per-message FETCH was unknown, and the two have
        # different fixes. Split and counted rather than guessed at; the message count says whether
        # the OR search is matching far more mail than the few small token emails it should.
        for uid in (data[0].split() if data and data[0] else []):
            if uid in seen_uids:
                continue
            seen_uids.add(uid)
            with perf("sent_tokens: fetch matched message", n=1):
                typ, d = M.uid("FETCH", uid, "(RFC822)")
            if typ != "OK" or not d or not d[0]:
                raise RuntimeError("Gmail fetch failed")
            raw = d[0][1] if isinstance(d[0], tuple) and len(d[0]) > 1 else b""
            txt = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            # not a bare substring test: a token must not be followed by another hex digit, so a
            # shorter token can never match inside a longer one. Real tokens are fixed-length
            # sha1 prefixes so this cannot bite today, but it is one line and removes the class.
            out.update(t for t in toks if re.search(re.escape(t) + r"(?![0-9a-fA-F])", txt))
    return out


def already_reported(M, toks, days=None):
    """Which fill-report tokens have already been sent. Registry first, Gmail for the rest.

    Nov 11: novig_reports measured 201.5s with a 0.4s snapshot read, so the cost is this lookup.
    The tokens are pure bookkeeping - "did I already tell Peter about this fill" - and belong in
    the store, not in a mailbox search.

    A token the store does not know is still checked in GMAIL rather than assumed unsent, because
    assuming unsent means messaging Peter about the same fill twice. Whatever Gmail then confirms
    is written back, so the store converges in a single run and later runs need no search at all.
    Fail-closed is unchanged: sent_tokens() still raises on a failed search or fetch."""
    toks = sorted({t for t in toks if t})
    if not toks:
        return set()
    hit = set()
    if registry.enabled():
        try:
            have = registry.token_set()
            hit = {t for t in toks if t in have}
        except Exception as ex:
            LOG.append(f"report-token store unreadable, using Gmail: {str(ex)[:50]}")
    rest = [t for t in toks if t not in hit]
    found = sent_tokens(M, rest, days=days) if rest else set()
    if found and registry.enabled():
        try:
            registry.put_tokens(found, outcome="reported")   # converge: next run needs no search
        except Exception:
            pass
    return hit | found


class ReportClaim:
    """Owns the "have I already told Peter about this fill" decision for one reporting pass.

    Nov 11 (Peter: "fix duplicate Novig fill notifications"): the old test was a Gmail search for
    the token email written AFTER the message went out. Gmail does not index a just-sent message
    before the next catch-up pass looks, so pass 2 saw nothing and re-sent everything - 27 fills
    delivered 70+ times in one afternoon, every repeat byte-identical.

    The claim is now an atomic registry WRITE taken BEFORE the send, so two overlapping passes
    cannot both win the same token. Gmail stays as the fallback for a store that cannot answer,
    searched once and lazily rather than per item.

    PARTIAL -> FULL is preserved untouched: the token carries status, filled_qty and filled_cost,
    so a 13,186-contract partial and the 44,000-contract fill that follows are different tokens
    and both report. Only a byte-identical repeat collides."""

    def __init__(self, M, toks, days=None):
        self.M, self.toks, self.days = M, list(toks), days
        self.reg = registry.enabled()
        self._gmail = None

    def _gmail_set(self):
        # fail-closed is unchanged: already_reported raises on a failed search rather than
        # answering "not yet reported", because that answer messages Peter about a fill twice.
        if self._gmail is None:
            self._gmail = already_reported(self.M, self.toks, days=self.days)
        return self._gmail

    def claim(self, tok):
        """True when THIS pass owns the send."""
        if self.reg:
            try:
                return registry.claim_token(tok)
            except Exception as ex:
                LOG.append(f"notify claim unavailable, using Gmail: {str(ex)[:50]}")
                self.reg = False   # one fallback for the rest of the pass, not one per item
        return tok not in self._gmail_set()

    def sent(self, tok):
        """Promote the claim to a completed send. The email remains the backup record."""
        if self.reg:
            try:
                registry.mark_handled([tok], "reported")
            except Exception as ex:
                LOG.append(f"notify mark failed: {str(ex)[:40]}")

    def failed(self, tok):
        """Drop the claim when the send did not go out, so the next pass retries immediately."""
        if self.reg:
            registry.release_token(tok)


def novig_refusal_writeback():
    """Carry the runner's PROVEN pre-submission refusal into the registry, and release that exposure.

    Nov 27 (Peter): "require exact order identity, fill_read=True, zero filled quantity and
    authoritative confirmation of no submission before releasing exposure. Make the release
    idempotent. Unknown or contradictory records must remain reserved."

    MEASURED defect: the Dogs order decided 2026-11-27T14:16:09Z reads `status=placed,
    filled_stake=None, reason=None` in the registry while the runner's log for run 46014376990 at
    14:16:06Z says "status refused; filled no". The runner records the proof durably - filled_qty 0,
    fill_read True, fill_read_src "not submitted" - and appends it to snapshot/novig_orders.json.
    novig_reports() above reads that snapshot and only ANNOUNCES it. Nothing wrote it back and nothing
    released the reservation taken before dispatch.

    Every decision rule lives in novig_writeback, which is pure and unit-tested; this function is only
    the plumbing: read, decide, persist, release, count. It writes NOTHING on an empty plan, so a run
    with no refusal costs one snapshot read.
    """
    import novig_writeback as nw
    if not book_live._read_token():
        print("novig writeback: no read token - nothing read, nothing released")
        return 0
    with perf("novig refusal writeback (read-only until a release is proven)"):
        recs = book_live.novig_results() or []
        rows = registry.rows()
    # registry.rows() returning None means the store was UNREADABLE. That is not "no refusals": it is
    # no evidence, and an unreadable authority may never release a dollar (same rule as the daily stop).
    if rows is None:
        print("novig writeback: registry unreadable - FAIL CLOSED, nothing released")
        return 0
    releases, other = nw.plan(recs, rows)
    done, failed = 0, 0
    for cid, row, field, why, _persist in releases:
        # Nov 29 (Peter): this re-found the leg by client_id ALONE while legs_by_cid now indexes by
        # either identity, so a live_more leg carrying only an order_id matched in the planner and
        # then came back None here - `continue` below, release silently dropped, reservation held.
        # Same identity rule in both places or the two disagree, which is how a release gets lost.
        leg = (row.get(field) if field != "live_more" else
               next((x for x in (row.get("live_more") or [])
                     if isinstance(x, dict)
                     and cid in {str(x.get(k) or "").strip() for k in ("client_id", "order_id")}), None))
        if not isinstance(leg, dict):
            continue
        if _persist:
            rec = next((r for r in recs if str((r or {}).get("client_id") or "").strip() == cid), {})
            nw.apply_to_leg(leg, rec)
            # Persist the proven zero BEFORE releasing the claim: a crash between the two leaves the
            # zero stored with the claim still held, and the NEXT pass retries the release -
            # novig_writeback returns RELEASE_AGAIN, re-checking the PERSISTED PROOF rather than
            # trusting its own mark (fix 2). The reverse order would free capacity with no record of
            # why. The comment that stood here claimed the claim "ages out"; claim_submission
            # explicitly does not, which is what made the leak permanent.
            if not registry.put_rows([row]):
                print(f"novig writeback: could not persist {cid} - claim NOT released")
                failed += 1
                continue
        # Nov 27 (Peter, fix 1): release the key the claim was actually TAKEN under. journal_intent
        # claims lane_strip(row["key"]) - the UNPREFIXED play key - while row["key"] carries the lane
        # prefix ("dogs|NBA|..."), and registry.release_submission pops only on an exact key+cid
        # match. So this released NOTHING for board, r1, ncs and dogs, every time, while `done` was
        # incremented regardless: the log asserted a release that never happened. With no staleness
        # expiry on the claim, that play was then blocked permanently - takes as well as rests -
        # until cleared by hand. It fired on exactly the path this function exists for: the runner's
        # pre-submission refusal.
        _rk = lane_strip(str(row.get("key") or "")) or str(row.get("key") or "")
        if registry.release_submission(_rk, cid):
            done += 1
            # Nov 29 (Peter: "yes fix it"). A venue refusal read AFTER the run that placed it used
            # to end the play for good. MEASURED: the 12K play on SF 49ers +1.5 -100 was dispatched
            # 06:16:06Z and looked placed, so the run wrote a real xpid; Novig's REJECTED with zero
            # filled only became readable at 06:20:18Z, four minutes later, through the runner's
            # order-status job. order_retryable() had correctly refused to retry in-run - the alert
            # even said "MATCHED QUANTITY NOT READ ... this is NOT a confirmed no-fill" - because
            # wrongly retrying a PLACED order risks a double bet. But nothing ever revisited it once
            # the proof DID arrive, and rest_bid() is on the take branch's call site, so there was
            # no resting fallback either. A fill-or-kill killed after the run was a silently lost
            # play, and 4 of our Novig orders have ended that way.
            #
            # This re-opens it on exactly the proof the release already required - the same
            # classify() decision, every gate intact - rather than on a second, weaker rule. Dropping
            # the xpid makes already_handled() answer "not handled" so the next run re-evaluates from
            # scratch (and may rest it); writing the xrty keeps the phone alert from repeating. That
            # is precisely the state an in-run refusal would have left behind, which is why this
            # reuses retry_tok() instead of inventing a marker.
            #
            # It re-opens, it does not re-place: the next run applies every lane gate, the lead-time
            # window, the daily caps and the duplicate claim before anything reaches a venue.
            _keys = {_rk, str(row.get("key") or "")} - {""}
            if not registry.reopen_tokens({pid(k) for k in _keys}, {retry_tok(k) for k in _keys}):
                print(f"novig writeback: {cid} released but NOT re-opened - play stays handled")
        else:
            # Not fatal, and never silent. A false "released" is what made the original defect
            # invisible, so a release that does not take effect is counted and named.
            failed += 1
            print(f"novig writeback: claim NOT released for {cid} on key {_rk!r} - the play stays "
                  f"blocked until a later pass retries or Peter clears it", flush=True)
    if done or failed or other:
        print(f"novig writeback: {done} proven refusal(s) written back and RELEASED, "
              f"{failed} release(s) did not take effect; "
              + "; ".join(f"{k} {len(v)}" for k, v in sorted(other.items())))
        for k, reasons in sorted(other.items()):
            if k == nw.HOLD:       # a HOLD is money still reserved: say which and why, every run
                for r in reasons[:12]:
                    print(f"   HOLD {r}")
    return done


def bm1_nofill_manual(x, head, fq, base, now=None):
    """Dec 7 (Peter, 11:16 AM: "MAKE IT SAY MANUAL"): a BM1 bot order that ended with NOTHING filled - a fill-or-kill the
    venue confirmed empty, or the last bid round - becomes his MANUAL PLAY at the alert price, once, while the game has
    not started. Sent only when the order store proves there is no bot fill or open order left on this play: every take
    leg placed for it read zero, no Novig result for it filled, and every other bid on file is proven ended. Anything
    unread or open -> no manual play (the NO PLAY report stands), so he is never told to double a bot bet.
    True when the manual alert went out (the caller then mutes the NO PLAY report)."""
    if head != "NOVIG NO FILL" or (fq and fq > 0):
        return False
    _b = str(base or "").split("|")
    if len(_b) >= 3 and (_b[0], "total" if _b[2] == "total" else "moneyline") in BM1_PAUSED:
        return False   # Dec 10 (Peter): a paused market never becomes a manual play push
    try:
        rows = [r_ for r_ in (registry.rows() or []) if r_.get("source") == "bm1"
                and lane_strip(str(r_.get("key") or "")) == base]
        fl = registry.fills()
    except Exception:
        return False
    if not rows or rows[-1].get("bm1_alert") is None:
        return False
    row = rows[-1]
    st = iso_t(row.get("start_utc"))
    if not st or (now or datetime.now(timezone.utc)) >= st:
        return False                                   # started (or unknown start): no manual play
    me = str(x.get("client_id") or "")
    done = {str((v or {}).get("client_id") or k): str((v or {}).get("state") or "").upper() for k, v in (fl or {}).items()}
    for r_ in rows:
        for t in [r_.get("live_order") or {}] + [y or {} for y in (r_.get("live_more") or [])]:
            if t.get("status") == "placed" and (_acct_fill(t) is None or float(_acct_fill(t) or 0) > 0):
                if str(t.get("order_id") or "") != me:
                    return False                       # a take filled, or its fill is unread
        lr = r_.get("live_rest") or {}
        if lr.get("status") == "placed" and str(lr.get("order_id") or "") != me:
            s_ = done.get(str(lr.get("order_id") or ""))
            if s_ is None or s_ in ("FILLED", "PARTIAL", "OPEN", "PENDING", "SENT", "UNKNOWN"):
                return False                           # another bid filled, is open, or its end is not on file
    if any(str((v or {}).get("play_key") or "").endswith(base) and str((v or {}).get("state") or "").upper()
           in ("FILLED", "PARTIAL") for v in (fl or {}).values()):
        return False
    sp, gm = (base.split("|") + ["", ""])[:2]
    nm = str(x.get("label") or "").split(" | ")[-1].split(" (")[0] or base
    p = {"play_key": base, "source": "bm1", "sport": sp, "game": gm, "bet": nm, "start_utc": row.get("start_utc"),
         "bm1_hr_price": row["bm1_alert"], "bm1_fair": row.get("bm1_fair"),
         "bm1_fair_src": "Pinnacle no-vig at the bot's decision"}
    if not bm1_once("m", dict(p, bet=None)):            # same token as the executor's (keyed by the play key)
        return False
    mins = int((st - (now or datetime.now(timezone.utc))).total_seconds() // 60)
    bm1_alert(p, "manual", r={"books": {}}, status=(
        f"MANUAL PLAY - the bot's Novig order ended with nothing filled, so only Hard Rock is left. The bot has no fill and "
        f"no open order on this game. Starts in {mins} min."))
    return True


def bm1_flag_for(base, flags=None):
    """The BM1 flag that started a play (the FIRST trigger for that game-direction - later ones are the same play), or {}."""
    if flags is None:
        try:
            flags = [json.loads(l) for l in open(BM1_FEED) if l.strip()]
        except Exception:
            flags = []
    best = {}
    for f in flags or []:
        if not isinstance(f, dict):
            continue
        b = bm1_bet(dict(f, fair_price=f.get("hr_price") if f.get("fair_price") is None else f.get("fair_price")))
        k = derive_key({"sport": f.get("league") or "", "game": f.get("game") or "", "bet": b}) if b else None
        if k == base and (not best or str(f.get("utc") or "") < str(best.get("utc") or "")):
            best = f
    return best


def bet_name(label):
    """'Nashville Predators ML' from 'NHL Nashville Predators @ Vancouver Canucks | Nashville Predators ML -270'."""
    return re.sub(r"\s[+-]\d{3,}$", "", str(label or "").split(" | ")[-1].split(" (")[0])


def novig_fill_line(x, fq, q, cost, ap):
    """Dec 10 (Peter: "I WANT FILL 1ST" / "MOST IMPORTANT INFO 1ST ALWAYS"): the one line that says what filled, at
    what price, for how much - the line a fill report leads with."""
    pay = fq / 100
    return (f"FILLED {'IN FULL' if q and fq >= q else 'PART'}: {bet_name(x.get('label'))}"
            + (f" at {lm.american(ap):+d}" if ap else "") + f" on Novig - risk ${cost:,.2f} to win ${pay - cost:,.2f}")


def bm1_report_head(x, head, fq, base, rows=None, flags=None, fill_line=None):
    """The heading, BET / GAME lines and ALERT / FAIR / BEST AVAILABLE / STATUS lines for a BM1 Novig result.

    Prices come from the order's own ledger row (bm1_alert, bm1_fair, bm1_best, bm1_bid). Dec 10 (Peter, on the
    Nashville -270 fill that read "not on file" three times: "MAKE TELEGRAM CLEAR"): the run's ledger row reaches the
    registry later than the fill, so when it is missing the lines fall back to the BM1 trigger itself (Hard Rock's
    price and Pinnacle's no-vig fair at the trigger) and the bot's own order price from the journal row - each labelled
    with where it came from. A field none of them has still reads 'not on file' - never guessed."""
    row, jr = {}, {}
    try:
        for r_ in (registry.rows() if rows is None else rows) or []:
            if lane_strip(str(r_.get("key") or "")) == base and r_.get("source") == "bm1":
                if r_.get("bm1_alert") is not None:
                    row = r_
                if (r_.get("live_order") or {}).get("limit") is not None:
                    jr = r_
    except Exception:
        row, jr = {}, {}
    fg = bm1_flag_for(base, flags) if row.get("bm1_alert") is None or row.get("bm1_fair") is None else {}
    kind = ("filled" if fq and fq > 0 else "none" if head == "NOVIG NO FILL" else "working")
    nm = bet_name(x.get("label"))   # the bet, price apart
    lab = str(x.get("label") or "")
    game = lab.split(" | ")[0] if " | " in lab else (fg.get("game") or "")
    st_t = iso_t(row.get("start_utc") or jr.get("start_utc") or fg.get("start_utc"))
    ap = lm.num(x.get("avg_price"))
    lo = jr.get("live_order") or {}
    if row.get("bm1_alert") is not None:
        a_line = f"ALERT PRICE: {nm} {int(row['bm1_alert']):+d} (Hard Rock)"
    elif fg.get("hr_price") is not None:
        a_line = f"ALERT PRICE: {nm} {int(fg['hr_price']):+d} (Hard Rock, at the trigger)"
    else:
        a_line = "ALERT PRICE: not on file"
    if row.get("bm1_fair") is not None:
        f_line = f"FAIR PRICE: {int(row['bm1_fair']):+d} (Pinnacle no-vig at the decision)"
    elif fg.get("fair_price") is not None:
        f_line = f"FAIR PRICE: {int(fg['fair_price']):+d} (Pinnacle no-vig at the trigger)"
    else:
        f_line = "FAIR PRICE: not on file"
    b = row.get("bm1_best")
    if b:
        b_line = f"BEST AVAILABLE: {int(b[0]):+d} {b[1]} (after fees, at the decision)"
    elif lo.get("limit") is not None:
        b_line = f"BEST AVAILABLE: {int(lo['limit']):+d} {str(lo.get('book') or 'novig').title()} (the bot's order limit - it fills at this or better)"
    else:
        b_line = "BEST AVAILABLE: not on file"
    st = {"filled": "BOT FILLED on Novig", "none": "NO PLAY - the Novig order ended with nothing filled",
          "working": "BOT ORDER WORKING on Novig (or its status is not confirmed yet - do not bet it by hand)"}[kind]
    px = (f" {lm.american(ap):+d}" if 0 < ap < 1 else f" {int(ap):+d}") if (kind == "filled" and ap) else ""
    bet = {"filled": fill_line or f"BET: {nm}{' at' + px if px else ''} on Novig - THE BOT HAS IT, nothing for you to do",
           "none": f"BET: {nm} - nothing was bet", "working": f"BET: {nm} on Novig - the bot's order"}[kind]
    when = f", starts {st_t.astimezone(lm.ET).strftime('%-I:%M %p ET %a')}" if st_t else ""
    return "\n".join([
        BM1_HEAD[kind], bet] + ([f"GAME: {game}{when}"] if game else []) + [
        a_line, f_line, b_line,
        f"STATUS: {st}" + (f" - bid {int(row['bm1_bid']):+d}" if row.get("bm1_bid") is not None else "")])


def novig_reports():
    """Oct 28: the home runner writes each Novig order's result to snapshot/novig_orders.json; report each new or
    changed result to Telegram once (token email = the record, the same pattern as the watchdog). Counts only in the log."""
    with perf("novig snapshot read (private repo)"):
        recs = book_live.novig_results() if book_live._read_token() else []
    if not recs:
        return 0
    # Nov 12 (Peter, "path 2 ok"): a resting bid's outcome is reported ONCE, promptly AT EXPIRY. The home
    # runner can be late refreshing an expired order (the Spurs and Chicago State NO FILLs landed ~16 h
    # after expiry), and the cloud cannot read Novig (451). So a GTT bid with nothing filled whose own
    # placed_utc + ttl_ms has passed is reported as expired, saying exactly what that rests on: nothing
    # filled AS OF THE LAST READ. A fill the runner finds later still reports as its own FILLED/PARTIAL
    # (different token); the late NO FILL shares the one canonical token, so it cannot repeat.
    def _expire(x):
        try:
            st0 = str(x.get("status") or "").upper()
            _k, _q = fq_read(x)
            if (str(x.get("tif") or "").upper() != "GTT" or _q
                    or st0 not in ("OPEN", "PENDING", "SENT", "UNKNOWN")):
                return x
            fmt_ = "%Y-%m-%dT%H:%M:%S"
            placed = datetime.strptime(str(x["placed_utc"])[:19], fmt_).replace(tzinfo=timezone.utc)
            exp = placed + timedelta(milliseconds=int(x.get("ttl_ms") or 0))
            if not int(x.get("ttl_ms") or 0) or datetime.now(timezone.utc) < exp + timedelta(minutes=2):
                return x
            last = datetime.strptime(str(x.get("updated_utc") or x["placed_utc"])[:19], fmt_).replace(tzinfo=timezone.utc)
            gap = (exp - last).total_seconds() / 60
            # Nov 19 (Peter): my first attempt at this returned x unchanged when the quantity was
            # unreadable. That was worse, not better: the row kept status OPEN and reported
            # "RESTING (nothing filled yet)" on a bid whose expiry had PASSED - two claims it could
            # not support - or, at PENDING/UNKNOWN, was dropped by the not-final guard and said
            # NOTHING at all about a live money event. An expiry that has passed with an unread
            # fill is its own state: report it, and report it as unresolved.
            when = exp.astimezone(lm.ET).strftime('%-I:%M %p')
            if not _k:
                return dict(x, status="UNKNOWN", _unresolved=True, _exp_note=(
                    f"Resting bid's expiry passed at {when} ET and the matched quantity could NOT "
                    f"be read ({x.get('fill_read_why') or 'no reason recorded'}), so whether any of "
                    "it filled is UNKNOWN. It is NOT confirmed unfilled. Check the Novig app."))
            note = (f"Resting bid expired {when} ET with nothing filled as of the last read "
                    + (f"({gap:.0f} min before expiry)." if gap >= 0 else "(read after expiry)."))
            return dict(x, status="EXPIRED", _exp_note=note)
        except Exception:
            return x
    recs = [_expire(x) for x in recs]
    # Nov 11: decide WHICH records are even reportable before touching Gmail. The status filters
    # below are pure arithmetic on the snapshot, so running them first means a run with nothing
    # final to report opens no IMAP connection and issues no search at all - and that is the
    # common case, because the home runner re-reads every 5 minutes while most orders sit
    # unchanged. Measured at 73s and 119s in the two passes of run 43070374073, AFTER the search
    # batching, so the remaining cost was the connection and the search themselves.
    def _final(x):
        st = str(x.get("status") or "?").upper()
        fq = fq_read(x)[1]
        if st in ("PENDING", "SENT", "UNKNOWN") and not fq:
            return stale_unknown(x)       # young = still settling; stale = an unresolved event
        if st == "FILLED" and not fq:
            # the venue says FILLED and we do not know how much. Silence was the old answer.
            return stale_unknown(x)
        return True
    # Nov 12 (Peter, item 5: "eliminate unnecessary Gmail reads from Novig fill reporting without
    # losing notifications"). The guard below asked "is any record FINAL?" when the question it
    # needed to ask was "is any record possibly UNREPORTED?". A FILLED row is final forever, and the
    # snapshot keeps 33 rows of which 28 are FILLED, so once any historical fill existed the
    # short-circuit could never fire again: every pass opened IMAP and ran a 60-token search to
    # re-learn that fills from weeks ago had already been reported. Measured 37.5s per pass.
    #
    # The bound is on the runner's OWN last-touch time, not on placed_utc, which is what makes it
    # safe: if the runner changes a row - the late NO FILL that landed ~16 h after expiry is the
    # real case - updated_utc moves and the row re-enters the window and reports as normal. A row
    # whose timestamps are missing or unparseable counts as IN the window, so an unknown row is
    # still reported; the failure direction is a redundant Gmail read, never a lost notification.
    RPT_WINDOW_H = float(os.environ.get("EXEC_NOVIG_RPT_WINDOW_H") or "48")

    def _recent(x):
        try:
            t = str(x.get("updated_utc") or x.get("placed_utc") or "")[:19]
            if not t:
                return True
            age = (datetime.now(timezone.utc) - datetime.strptime(
                t, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)).total_seconds() / 3600.0
            return age <= RPT_WINDOW_H
        except Exception:
            return True   # unparseable: treat as reportable rather than risk dropping a fill

    # Dec 6: BM1's 10-minute re-posts add a row per round, which could push an older lane's long-resting bid out of
    # the last 30 before the runner reads its fill - and then that fill would never be reported. A row the runner
    # CHANGED in the last hour is the only kind that can carry a new outcome (it re-reads every 5 minutes), so those
    # join the window wherever they sit. Not the whole file: each candidate costs a claim read on every pass.
    def _changed_lately(x):
        try:
            t = str(x.get("updated_utc") or "")[:19]
            return bool(t) and (datetime.now(timezone.utc) - datetime.strptime(t, "%Y-%m-%dT%H:%M:%S").replace(
                tzinfo=timezone.utc)).total_seconds() <= 3600
        except Exception:
            return False
    _win = recs[:-30][-570:]
    cand = [x for x in _win if _changed_lately(x)] + [x for x in recs[-30:] if _recent(x)]
    _aged = len(recs[-30:]) - sum(1 for x in recs[-30:] if _recent(x))
    if not any(_final(x) for x in cand):
        print(f"novig fill reports: nothing final to report in the last {RPT_WINDOW_H:.0f}h "
              f"(no Gmail connection opened; {_aged} older row(s) already reported)")
        return 0
    n = 0
    M = imap_open()
    try:
        # Nov 11: this ran ONE UNBOUNDED gsearch_strict PER RECORD - up to 30 serial X-GM-RAW
        # searches over the whole mailbox, measured at 67.4s. Same shape as the read_manual and
        # already_handled defects: a per-item Gmail search with no date bound. The tokens for every
        # record are now resolved in one bounded OR search before the loop, which then only looks
        # the answer up. Report-or-not decisions are unchanged; a token already sent still suppresses.
        # FAILS CLOSED as before: the search raises on failure rather than reporting a fill twice.
        def _st(x):
            """Status for the report token. Nov 12 (Peter): a resting bid that expires unfilled can read
            EXPIRED, then CANCELED, then CANCELLED. Same outcome, different token = the same NO FILL sent
            twice (11:13 and 11:21). Every final nothing-filled state is one outcome."""
            st = str(x.get("status") or "?").upper()
            # Nov 19 (Peter, safeguard 2 + "dedupe must not suppress a correction"): an unreadable
            # quantity used to canonicalise to NOFILL, so an UNKNOWN row and a genuinely confirmed
            # no-fill shared one token - and whichever arrived second was suppressed as a repeat.
            # Only a READ zero is a no-fill; an unknown keeps its own status and its own token.
            _k, _q = fq_read(x)
            if _k and not _q and st not in ("OPEN", "PENDING", "SENT", "UNKNOWN", "REFUSED", "REJECTED", "FILLED"):
                return "NOFILL"
            return st
        def _tk(x, canon=True):
            return "xnvr" + hashlib.sha1(
                f"{x.get('client_id')}|{_st(x) if canon else str(x.get('status') or '?').upper()}|"
                f"{(lambda k, q: str(q) if k else 'unread')(*fq_read(x))}|"
                f"{x.get('filled_cost')}".encode()).hexdigest()[:12]
        claimer = ReportClaim(M, [_tk(x, c) for x in cand for c in (True, False)])
        _lanes, _lkeys = lane_lookup([x.get('play_key') for x in cand], with_keys=True)
        # Nov 12 (Peter): record client_id -> Novig order id the first time a result row carries
        # both. This is the only place the two ids meet: novig_place returns a local uuid4 because
        # Novig's id does not exist at dispatch time, and fills carry Novig's id. Without the
        # mapping the bot cannot reconcile its own orders against its own fills. Best-effort and
        # additive - a failure here costs reconciliation, never an order.
        if registry.enabled():
            try:
                pairs = {str(x.get("client_id")): str(x.get("order_id"))
                         for x in recs
                         if x.get("client_id") and x.get("order_id")
                         and str(x.get("client_id")) != str(x.get("order_id"))}
                if pairs:
                    registry.put_venue_ids(pairs)
            except Exception as ex:
                LOG.append(f"venue id mapping not stored: {str(ex)[:50]}")
            # Stage 3 (Peter, Nov 13): persist the CONFIRMED outcome of each order - status,
            # filled stake, average price, fee basis - so an execution price exists somewhere the
            # CLV ledger can reach. These rows already carry it; until now the report path read
            # them, sent a message and dropped them, leaving the Gmail ledger as the only record.
            # Best-effort and additive, exactly like the mapping above: a failure costs
            # reconciliation, never an order, and nothing in the execution path reads it.
            try:
                registry.put_fills(recs)
            except Exception as ex:
                LOG.append(f"fill outcomes not stored: {str(ex)[:50]}")
        for x in cand:
            st = str(x.get("status") or "?").upper()
            if (st in ("PENDING", "SENT", "UNKNOWN") and not fq_read(x)[1]
                    and not stale_unknown(x)):
                continue   # not final yet: report when it settles (the home PC re-reads every 5 min)
            if st == "FILLED" and not fq_read(x)[1] and not stale_unknown(x):
                continue   # status says filled but the amount isn't confirmed yet; reported once stale
            c, q = lm.num(x.get("price")) or 0, int(x.get("qty") or 0)
            # Nov 19 (Peter, PRIORITY 1): "Null, missing or unreadable fill quantity is UNKNOWN."
            # fq_read answers (known, qty) and fq_zero_proven says whether a ZERO here is backed by
            # a read. fq alone can never distinguish them, which is what made the bug invisible.
            fq = fq_read(x)[1]
            cost = x.get("filled_cost")
            tok = _tk(x)
            if not claimer.claim(tok):
                continue   # already sent, or another overlapping pass is sending it right now
            if _tk(x, False) != tok:
                # a report sent under the OLD (raw status) token already told him this outcome
                if not claimer.claim(_tk(x, False)):
                    claimer.sent(tok)
                    continue
                claimer.sent(_tk(x, False))
            ap = lm.num(x.get("avg_price"))
            head = novig_head(x)
            # an immediate fill-or-kill NO FILL is muted; a RESTING (GTT) bid that expires unfilled is still reported
            # once (its outcome, Nov 12 audit), since that is the end of a bid he was told went out
            # A confirmed zero-fill fill-or-kill stays muted (Peter, 12 Nov: "no fill i dont
            # need"). An UNKNOWN status is never muted: it is the one that needs him to look.
            _is_bm1 = _lanes.get(lane_strip(str(x.get("play_key") or ""))) == "BM1"
            # Dec 7 (Peter: "never leave me guessing"): a BM1 fill-or-kill that came back empty IS reported - it ends
            # the play, and his last word from the bot was BOT ORDER WORKING.
            _mute_nofill = head == "NOVIG NO FILL" and x.get("tif") != "GTT" and not _is_bm1
            # Dec 6 (BM1 re-posts): every 10-minute BM1 round would otherwise put a RESTING and a NO FILL on his phone.
            # The first bid was announced; a FILL on any round, an UNKNOWN and the LAST round's no-fill still report.
            if (not _mute_nofill and x.get("tif") == "GTT"
                    and _lanes.get(lane_strip(str(x.get("play_key") or ""))) == "BM1"
                    and (head == "NOVIG RESTING (nothing filled yet)"
                         or (head == "NOVIG NO FILL" and not bm1_last_round(x)))):
                _mute_nofill = _bm1_quiet = True
            else:
                _bm1_quiet = False
            # Nov 13 (Peter, requirement 2): the lane and the venue order id were missing from every
            # Novig fill report - the Utah/Houston RESTING message carried neither, so a report could
            # not be tied to a lane or looked up in the Novig app. Both are already on the snapshot
            # row (play_key, order_id); only the message omitted them. Kalshi reports have always
            # carried the lane because they print row["key"], which is lane-prefixed.
            # The registry carries the lane; the runner's play_key does not (see lane_lookup).
            _base = lane_strip(str(x.get('play_key') or ''))
            _ltag = f"[{_lanes.get(_base) or lane_from_key(x.get('play_key'))}]"
            msg = f"{_ltag} {head}: {x.get('label') or ''}"
            # Dec 10 (Peter: "I WANT FILL 1ST" / "MOST IMPORTANT INFO 1ST ALWAYS"): a fill leads with what filled, the
            # price and risk / to win - right under the BM1 status heading, or as the first line in every other lane.
            _fill = (novig_fill_line(x, fq, q, cost if cost is not None else fq * c / 100, ap) if fq > 0 else None)
            if _fill and not _is_bm1:
                msg = f"{_ltag} {_fill}\n" + msg
            if _is_bm1 and not _mute_nofill and bm1_nofill_manual(x, head, fq, _base):
                _mute_nofill = True   # Dec 7 (Peter: "MAKE IT SAY MANUAL"): the MANUAL PLAY alert went out instead
            if _is_bm1:   # Dec 7 (Peter): the status heading and the four price lines lead every BM1 alert
                msg = bm1_report_head(x, head, fq, _base, fill_line=_fill) + "\n" + msg
            # Nov 19 (Peter, priority 3): "Trigger, order, delayed fill and final grade must share
            # the same actual play ID." This message carried the VENUE order id and no xpid at all,
            # so a delayed fill could not be tied to the trigger that caused it. pid() is computed
            # from the LANE-PREFIXED key, and the runner's row carries the key WITHOUT its prefix
            # (see lane_lookup) - so hashing the row's own key would have produced a different id
            # for the same play. The prefixed key comes back from the same registry pass that
            # resolves the lane, and when it cannot be resolved the id says so instead of guessing.
            _fullkey = _lkeys.get(_base)
            msg += f"\nID: {pid(_fullkey) if _fullkey else 'unavailable (lane not resolved)'}"
            # Nov 19 (Peter): the body is derived from the HEAD, not from a second set of status
            # tests. My Part 1 edit re-derived them and the two disagreed: a confirmed-OPEN resting
            # bid got the head "RESTING" and then the body "STATUS UNKNOWN: the venue did not
            # report a usable status (OPEN)" - OPEN is a perfectly usable status, and a message
            # whose body contradicts its own headline is the thing this whole task is about.
            # One producer, so they cannot drift apart again.
            _asked_line = f"\nlimit {lm.american(c):+d}, ${q * c / 100:,.2f} requested"
            if fq > 0:   # the headline fill line is at the top (_fill); the detail stays here
                msg += (f"\n{fq:,} of {q:,} contracts" + (f" at avg {lm.american(ap):+d}" if ap else ""))
            elif head == "NOVIG NO FILL":
                msg += (_asked_line + f"; venue confirms zero matched quantity ({st})"
                        + (f", read from the {x['fill_read_src']}" if x.get("fill_read_src") else ""))
            elif st == "OPEN":
                msg += _asked_line + ("; nothing matched as of the last read" if fq_zero_proven(x)
                                      else "; whether any of it has matched is NOT confirmed")
            elif st in ("REFUSED", "REJECTED"):
                pass          # nothing was placed; the reason line below carries the detail
            elif st in ("CANCELED", "CANCELLED", "EXPIRED"):
                # terminal status, but the zero is not proven - the two halves of the no-fill test
                msg += (_asked_line + f"\nThe venue reports {st}, but NO read confirms the matched"
                        " quantity, so whether any of it filled is UNKNOWN."
                        "\nThis is NOT a no-fill. Check the Novig app before acting on it.")
            else:
                msg += (_asked_line
                        + "\nSTATUS UNKNOWN: the venue did not report a usable status"
                        + (f" ({st})" if st else "")
                        + ", so whether this matched is NOT known."
                        "\nThis is NOT a no-fill. Check the Novig app before acting on it.")
            if x.get("tif") == "GTT" and st == "OPEN" and not x.get("_unresolved"):
                _ttl = lm.num(x.get("ttl_ms")) or 0
                msg += (("\nBM1 take: the rest rests at this price until 5 min before the start (cancel in the Novig app "
                         "if needed)." if _ttl > 15 * 60 * 1000 else
                         "\nBM1 bid: lives 10 min, then re-posted at the current fair (cancel in the Novig app if needed).")
                        if _lanes.get(lane_strip(str(x.get("play_key") or ""))) == "BM1"
                        else "\nResting until 30 min before the start (cancel in the Novig app if needed).")
            if not fq_read(x)[0]:
                msg += ("\nMATCHED QUANTITY NOT READ"
                        + (f" ({x['fill_read_why']})" if x.get("fill_read_why") else "")
                        + " - this is NOT a confirmed no-fill.")
            if x.get("_exp_note"):
                msg += "\n" + x["_exp_note"]
            if x.get("error"):
                msg += f"\n{str(x['error'])[:160]}"
            if x.get("order_id"):
                msg += f"\nNovig order id: {x['order_id']}"
            # Nov 13 (Peter): "Telegram API success is verified before marking a notification
            # delivered." tg() now returns a verdict Telegram itself confirmed - it used to return
            # None, so this promoted the claim after a call that could have delivered nothing, and
            # an ok:false (blocked bot, wrong chat) marked the fill reported forever.
            _tg_ok = True
            if not _mute_nofill:   # Nov 12 (Peter: "no fill i dont need"): claim + email record kept, no phone message
                try:
                    _tg_ok = bool(tg(msg))
                except Exception as ex:
                    _tg_ok = False
                    LOG.append(f"novig report send failed: {str(ex)[:50]}")
            # ntfy is INDEPENDENT (Peter: "existing ntfy delivery continues independently") and gets
            # its OWN one-time token, so a Telegram retry can never duplicate it on his phone. If
            # the claim store cannot answer, the copy is SENT: a duplicate ntfy beats a missed fill.
            try:
                if not _mute_nofill:
                    _nt = tok + "n"
                    _send_ntfy = (not registry.enabled()) or bool(registry.claim_token(_nt))
                    if _send_ntfy and not push(head.title(), msg, mirror=False):
                        if registry.enabled():
                            registry.release_token(_nt)   # not delivered: let the next pass retry
                    elif _send_ntfy and registry.enabled():
                        # Jan 1 2027: a delivered copy must be marked 'reported'. Left 'pending', the claim went
                        # stale after NOTIFY_STALE_MIN and was re-won, so while Telegram is OFF (the Telegram
                        # leg never confirms, the main claim is dropped every pass) one NOVIG FILLED reached
                        # ntfy every ~15 min - about 90 repeats in 24h.
                        registry.mark_handled([_nt], "reported")
            except Exception as ex:
                LOG.append(f"novig report ntfy copy failed: {str(ex)[:40]}")
            if not _tg_ok:
                # Nothing CONFIRMED on Telegram: drop the claim so the next pass retries. The ntfy
                # leg keeps its own token, so the retry re-sends Telegram only - no duplicates.
                claimer.failed(tok)
                LOG.append(f"novig report NOT confirmed on Telegram, will retry: {head}")
                continue
            claimer.sent(tok)
            try:
                if not _bm1_quiet:   # Dec 6: no backup email per 10-minute BM1 round either - the claim is the record
                    send(f"Bets Novig order: {head.replace('NOVIG ', '')}", msg + f"\n\n{tok}")
            except Exception:
                pass   # backup record only; the registry claim above is the authority
            n += 1
    finally:
        imap_close(M)
    print(f"Novig order reports sent: {n}")
    return n


def kalshi_rest_reports():
    """Oct 30 (Muse): a Kalshi resting bid that fills must message Peter at fill time (the next run, within ~10 min),
    not ride a later summary. Reads the bot's placed Kalshi resting bids (last 2 days) from its own 'Bets LIVE:' ledger
    rows, checks each order, and messages once per new fill amount (token email = the record). Counts only in the log."""
    # Nov 12 (Peter, "eliminate the remaining Kalshi Gmail dependency"). The connection was opened
    # UNCONDITIONALLY, so a cycle with nothing to report still paid ~4s of IMAP to do nothing - and
    # on the 15-minute fill-reports schedule that is every cycle with no open resting bid, which is
    # most of them (this run: 0 order(s) of 21 ledger rows).
    #
    # Gmail is still reached for exactly what it was before, and never less: the ledger RESCAN when
    # the private store gave no rows, and already_reported()/ReportClaim() for any token the store
    # does not already know. Those are the fallbacks that stop a fill being reported twice, and
    # removing them would turn "unknown" into "not reported" - so they stay. This only declines to
    # DIAL when no caller needs it.
    _M = {"c": None}

    def M_():
        if _M["c"] is None:
            _M["c"] = imap_open()
        return _M["c"]
    n = 0
    try:
        # Nov 11: this re-scanned "Bets LIVE:" with its own RFC822 fetch per email - the identical
        # work bot_orders() had already done moments earlier in the same run, measured at 68.6s.
        # It now reuses those parsed rows. The 2-day window is preserved by filtering on
        # decided_utc, so the set of resting orders checked is the same as before even though
        # bot_orders() reads a 4-day window. An empty cache (bot_orders not run, or unreadable)
        # falls back to the original scan, so this can only be faster, never blinder.
        cut = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d")
        rests = {}
        src_rows, reused = list(LEDGER_ROWS), bool(LEDGER_ROWS)
        if not reused:
            # Nov 12 (Peter, "can you get rid of gmail dependency"). MEASURED on run 43277872370:
            # this fallback cost 611.3s - over ten minutes, the single largest cost in the run and
            # the reason run times crept from 6 to 15 minutes - and it found ZERO resting orders.
            # The log line was "kalshi resting check: 0 order(s), rows rescanned".
            #
            # The Nov 11 fix reused bot_orders()'s parsed rows, but when that cache is empty - a
            # failed first pass, or a run where bot_orders could not populate it - the fallback was
            # the ORIGINAL full IMAP scan: a SEARCH plus one RFC822 fetch per email, ~200 serial
            # round trips. The private store holds the same ledger rows verbatim and answers in
            # 0.46s, so it is tried BEFORE Gmail. Gmail remains the last resort, so this can only
            # be faster, never blinder - the same guarantee the Nov 11 comment makes.
            try:
                if registry.enabled():
                    _sr = registry.rows()
                    if _sr:
                        src_rows, reused = list(_sr), True
                        print(f"kalshi resting check: {len(_sr)} ledger row(s) from the private store")
            except Exception as ex:
                LOG.append(f"kalshi rest: store read failed, using Gmail: {str(ex)[:50]}")
        if not reused:
            since = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%d-%b-%Y")
            typ, data = M_().uid("SEARCH", None, "SUBJECT", '"Bets LIVE:"', "SINCE", since)
            for uid in (data[0].split() if typ == "OK" and data and data[0] else []):
                typ, d = M_().uid("FETCH", uid, "(RFC822)")
                if typ != "OK" or not d or not d[0]:
                    continue
                txt = body_text(d[0][1])
                i = txt.rfind("LEDGER (machine-readable")
                if i < 0:
                    continue
                try:
                    rows, _ = json.JSONDecoder().raw_decode(txt[txt.index("[", i):])
                except Exception:
                    continue
                src_rows.extend(rows)
        for row in src_rows:
            lo = row.get("live_rest") or {}
            if lo.get("book") == "kalshi" and lo.get("status") == "placed" and lo.get("order_id"):
                if reused and str(row.get("decided_utc") or "")[:10] < cut:
                    continue   # keep the original 2-day window
                rests[str(lo["order_id"])] = (row, lo)
        print(f"kalshi resting check: {len(rests)} order(s), rows {'reused' if reused else 'rescanned'}")
        k_res = {}
        for oid in rests:
            try:
                k_res[oid] = (book_live._k_call("GET", f"/portfolio/orders/{oid}")[1].get("order") or {})
            except Exception:
                k_res[oid] = None
        k_toks = {}
        for oid, o in k_res.items():
            if not o:
                continue
            fc = lm.num(o.get("fill_count_fp")) or lm.num(o.get("fill_count")) or \
                ((lm.num(o.get("taker_fill_count")) or 0) + (lm.num(o.get("maker_fill_count")) or 0))
            if fc:
                k_toks[oid] = "xkrf" + hashlib.sha1(f"{oid}|{fc}".encode()).hexdigest()[:12]
        already = already_reported(M_(), list(k_toks.values()), days=2) if k_toks else set()
        for oid, (row, lo) in rests.items():
            try:
                st, d = (0, {"order": k_res.get(oid) or {}})
            except Exception:
                continue
            o = d.get("order") or {}
            fc = lm.num(o.get("fill_count_fp")) or lm.num(o.get("fill_count")) or \
                ((lm.num(o.get("taker_fill_count")) or 0) + (lm.num(o.get("maker_fill_count")) or 0))
            # Nov 12 (Peter, Telegram audit): a Kalshi resting bid that ENDS must be reported once, promptly.
            # This loop only ever reported FILLS, so a bid that expired unfilled was silent forever. Unlike
            # Novig, Kalshi is read directly: the report rests on Kalshi's own order record, read this run.
            _stt = str(o.get("status") or "").lower()
            if _stt in ("canceled", "cancelled", "expired"):
                _rem0 = lm.num(o.get("remaining_count_fp")) or lm.num(o.get("remaining_count")) or 0
                _init = lm.num(o.get("initial_count_fp")) or lm.num(o.get("initial_count")) or ((fc or 0) + _rem0)
                _etok = "xkex" + hashlib.sha1(str(oid).encode()).hexdigest()[:12]
                _cl = ReportClaim(M_(), [_etok], days=2)
                try:
                    _won = _cl.claim(_etok)
                except Exception as ex:
                    LOG.append(f"kalshi expiry claim unavailable: {str(ex)[:40]}")
                    _won = False   # cannot prove it was not already sent: skip, the next run retries
                if _won:
                    try:
                        _exp = datetime.fromisoformat(str(lo.get("expires_utc")).replace("Z", "+00:00"))
                        _early = datetime.now(timezone.utc) < _exp - timedelta(minutes=5)
                        _when = _exp.astimezone(lm.ET).strftime("%-I:%M %p") + " ET"
                    except Exception:
                        _early, _when = False, "its expiry"
                    _head = "KALSHI RESTING BID CANCELLED EARLY" if _early else "KALSHI RESTING BID EXPIRED"
                    _msg = (f"{_head}: {row.get('key', '').replace('|', ' ')}\n"
                            + (f"Nothing filled. " if not fc else f"{fc:g} of {_init:g} contracts filled; the other {_rem0:g} did not. ")
                            + (f"Cancelled before its {_when} expiry. " if _early else f"Expired {_when}. ")
                            + "Source: Kalshi's own order record, read this run (status " + _stt + ").")
                    try:
                        push(_head.title(), _msg, mirror=False)
                        tg(_msg)
                        _cl.sent(_etok)
                        try:
                            send(f"Bets Kalshi order: {_head.replace('KALSHI ', '')}", _msg + f"\n\n{_etok}")
                        except Exception:
                            pass
                        n += 1
                    except Exception:
                        _cl.failed(_etok)
            if not fc:
                continue
            tok = k_toks.get(oid) or ("xkrf" + hashlib.sha1(f"{oid}|{fc}".encode()).hexdigest()[:12])
            if tok in already:
                continue   # already reported for this fill amount (one batched search above)
            rem = lm.num(o.get("remaining_count_fp")) or lm.num(o.get("remaining_count")) or 0
            head = "KALSHI RESTING BID FILLED" if not rem else "KALSHI RESTING BID PARTIAL FILL"
            # Nov 18 (Peter): the cutoff printed here is KALSHI'S, read back from this order, not
            # the one we sent at placement. "We asked for an expiry" is not "the order expires" -
            # the other transcoded venue silently turned a 3-minute order into a day order with a
            # null good-till-time. If the venue reports no expiry on a still-resting order, say so
            # loudly rather than printing a time from our own record: a resting bid with no venue
            # cutoff can fill after the game has started, at a pregame number.
            _vexp, _vfield = book_live.kalshi_order_expiry(o)
            if rem and _vexp:
                _until = (f"; {rem:g} still resting until "
                          f"{_vexp.astimezone(lm.ET):%-I:%M %p} ET (Kalshi's own {_vfield})")
            elif rem:
                _until = (f"; {rem:g} still resting and KALSHI REPORTS NO EXPIRY on this order - "
                          f"treat as potentially fillable past the cutoff and check it")
            else:
                _until = ""
            msg = (f"{head}: {row.get('key', '').replace('|', ' ')}\n{fc:g} contracts at the {lo.get('limit')} limit"
                   + _until)
            push(head.title(), msg, mirror=False)
            tg(msg)
            try:
                send(f"Bets Kalshi order: {head.replace('KALSHI ', '')}", msg + f"\n\n{tok}")
                # Nov 11: the token ALSO goes to the store, so the next run answers "already
                # reported" without a Gmail search. The email stays the backup record.
                if registry.enabled():
                    registry.put_tokens([tok], outcome="reported")
            except Exception:
                pass
            n += 1
    finally:
        if _M["c"] is not None:
            imap_close(_M["c"])
    print(f"Kalshi resting-fill reports sent: {n}")
    return n


def books_snapshot(r):
    """Queue #7 price capture (Nov 2, Peter yes): every book's after-fee price at the alert line at decision time.
    Logging only - never used for a decision; any problem returns None so the run is unaffected."""
    try:
        if not r.get("books"):
            return None
        out = {}
        for b in BOOKS:
            x = (r.get("books") or {}).get(b) or {}
            if x.get("status") == "ok":
                out[b] = {"best_after_fee": (int(x["best_price_american"]) if x.get("best_price_american") is not None else None), "line": book_line(x),
                          "exact_line": bool(x.get("exact_line")),
                          "dollars_at_alert_or_better": round(float(x.get("dollars_at_alert_price_or_better") or 0), 2)}
            else:
                out[b] = {"status": x.get("status", "not checked")}
        return out
    except Exception:
        return None


_OLDRULE_FEED = {}


def old_rule_block(r):
    """Nov 2 (Peter yes): tag a play the OLD first-side rule (any earlier sent alert) would have blocked but the new
    live-only rule lets through, so the rule change can be measured. Logging only; any problem returns None."""
    try:
        e = r.get("entry")
        if not e:
            return None
        if "feed" not in _OLDRULE_FEED:
            _OLDRULE_FEED["feed"] = load_feed()
        feed = _OLDRULE_FEED["feed"]
        fs = agree_rules.first_side(e, feed)
        if not fs or agree_rules.first_side(e, feed, live_only=True):
            return None
        return {"bet": fs.get("bet"), "book": fs.get("book"), "alert_utc": fs.get("alert_utc")}
    except Exception:
        return None


def _cap_units(asked, am, unit=None):
    """Spec #4 unit: to-win $300 (Nov 9; was $200). Plus money counts risk/unit; minus money counts to-win/unit.

    THE DIVISOR IS THE LANE'S UNIT, not a constant. Left at 200 while LIVE_UNIT moved to 300, a full-size Lane 1
    play scored 1.5 units and tripped the 1.0-unit stacking cap on every order. The board pilot reintroduces exactly
    that hazard in the other direction: a $200-to-win board play divided by 300 would score 0.67 units and under-count
    its own exposure. So the unit travels with the play (Peter, 11 Nov: "correct the existing $200/$300
    accounting-divisor mismatch"). Defaults to LIVE_UNIT, so Lane 1 is unchanged."""
    asked, am, u = float(asked or 0), float(am or 0), float(unit if unit else LIVE_UNIT)
    if asked <= 0 or am == 0:
        return 0.0
    # Matches Peter's rule exactly: plus money counts RISK/300 because a plus-money unit IS $300
    # risked; minus money counts TO-WIN/300 because a minus-money unit is $300 to win. I briefly
    # changed both branches to payout/300 on Nov 10 when I changed live_stake; reverted with it.
    return asked / u if am > 0 else asked * 100.0 / abs(am) / u


def stack_cap_report(r):
    """Spec #4 STACKING CAP - REPORT ONLY (Peter yes, Nov 2). Never changes an order. Counts this play's live order +
    resting bid + top-ups at asked stake (a bid that can fill is exposure) and flags anything over 1.0 unit. Held
    positions: the duplicate rule already skips a play when the same side is held on a readable book, so held
    before = 0 on readable books; Hard Rock is never readable (labelled unknown). Any problem returns None."""
    try:
        lv = r.get("live") or {}
        orders = [lv.get("order"), lv.get("rest")] + list(lv.get("more") or [])
        bad = ("fail", "reject", "error", "cancel", "skip", "refus", "not ", "none")
        units = 0.0
        for o in orders:
            if not o or any(w in str(o.get("status") or "").lower() for w in bad):
                continue
            units += _cap_units(o.get("asked_stake"), o.get("limit") or o.get("avg_price"),
                                live_unit(r.get("live"), (r.get("live") or {}).get("lane")))
        if units <= 0:
            return None
        return {"order_units": round(units, 3), "held_units_before": 0.0,
                "held_source": "positions read (duplicate rule); Hard Rock unknown",
                "would_cap": units > 1.0 + 1e-6, "trim_to_units": 1.0 if units > 1.0 + 1e-6 else None}
    except Exception:
        return None


# Nov 3 (Peter 4:38 PM, rulebook v5 price check, option b): at the moment of a live order, re-read Pinnacle. Fresher than
# PIN_MAX_AGE_S -> the order goes, with Pinnacle's age, no-vig fair and our gap to it logged. Stale or missing -> the
# live order is skipped (logged). Never an edge gate: the gap is recorded only.
PIN_MAX_AGE_S = int(os.environ.get("PIN_MAX_AGE_S", "") or "300")
PIN_SPORT = {"NFL": "americanfootball_nfl", "NCAAF": "americanfootball_ncaaf", "NBA": "basketball_nba",
             "NCAAB": "basketball_ncaab", "NHL": "icehockey_nhl", "MLB": "baseball_mlb"}
_PIN, _PIN_AT, _PIN_USAGE = {}, {}, {}   # usage: The Odds API quota headers from the last read (counts only, printed at run end)
# Dec 9 (BM1 Detroit Red Wings ML NO PLAY): the check only read spreads and totals, so every BM1 NHL moneyline - in BM1's
# approved scope - was refused as "not mapped". NHL reads now include Pinnacle's moneyline (h2h); the freshness rule
# (PIN_MAX_AGE_S) is unchanged. Other sports' moneylines stay unmapped (no lane trades them).
PIN_ML_SPORTS = {"icehockey_nhl"}


def _pin_events(sk):
    at = _PIN_AT.get(sk)
    if sk not in _PIN or (at and (datetime.now(timezone.utc) - at).total_seconds() > 240):   # re-read on long runs
        key = os.environ.get("ODDS_API_KEY", "")
        _PIN[sk] = None
        if key:
            try:
                url = (f"https://api.the-odds-api.com/v4/sports/{sk}/odds?bookmakers=pinnacle"
                       f"&markets={'h2h,spreads,totals' if sk in PIN_ML_SPORTS else 'spreads,totals'}"
                       f"&oddsFormat=american&dateFormat=iso&apiKey={key}")
                with urllib.request.urlopen(url, timeout=20) as resp:
                    _PIN[sk] = json.loads(resp.read().decode())
                    _PIN_USAGE.update({k: resp.headers.get(k) for k in ("x-requests-used", "x-requests-remaining", "x-requests-last")})
                    _PIN_USAGE["calls_this_run"] = _PIN_USAGE.get("calls_this_run", 0) + 1
                _PIN_AT[sk] = datetime.now(timezone.utc)
            except Exception:
                _PIN[sk] = None
    return _PIN[sk]


def pin_check(p, lc, now):
    """{'ok', 'age_s', 'changed_s', 'pin_line', 'fair_am', 'gap_pct', 'why'} for the live candidate lc (our book, line, price
    after fee). age_s = how old our Pinnacle read is (the guard); changed_s = time since Pinnacle last moved this market
    (logged only: a steady price is still a current price)."""
    out = {"ok": False, "age_s": None, "changed_s": None, "pin_line": None, "fair_am": None, "gap_pct": None, "why": ""}
    try:
        lg = (p.get("sport") or "").upper()
        sk = PIN_SPORT.get(lg)
        if not sk or not os.environ.get("ODDS_API_KEY"):
            out["why"] = "Pinnacle not readable here (no key or sport)"
            return out
        evs = _pin_events(sk)
        if evs is None:
            out["why"] = "Pinnacle read failed"
            return out
        teams = lm.split_teams(p.get("game") or "")
        mt, sd, _, _ = bc.parse_bet(p.get("bet") or "", teams, lg) if teams else (None, None, None, None)
        if (mt not in ("total", "spread", "moneyline") or sd is None
                or (mt == "moneyline" and sk not in PIN_ML_SPORTS)):
            out["why"] = "bet not mapped to a Pinnacle market"
            return out
        tt = [lm.toks(x, lg) for x in teams]
        ev = next((e for e in evs if all(any(t & lm.toks(n, lg) for n in (e.get("home_team"), e.get("away_team"))) for t in tt)), None)
        if not ev:
            out["why"] = "game not on Pinnacle"
            return out
        bk = next((b for b in ev.get("bookmakers") or [] if b.get("key") == "pinnacle"), None)
        mkey = {"total": "totals", "spread": "spreads", "moneyline": "h2h"}[mt]
        mk = next((m for m in (bk or {}).get("markets") or [] if m.get("key") == mkey), None)
        if not mk or len(mk.get("outcomes") or []) != 2:
            out["why"] = "Pinnacle has no price for this market"
            return out
        lu = iso_t(mk.get("last_update") or (bk or {}).get("last_update"))
        out["changed_s"] = round((now - lu).total_seconds()) if lu else None
        out["age_s"] = round((now - _PIN_AT[sk]).total_seconds()) if _PIN_AT.get(sk) else None
        oc = mk["outcomes"]
        if mt == "total":
            mine = next((o for o in oc if o.get("name", "").upper() == sd), None)
        else:
            mine = next((o for o in oc if lm.toks(o.get("name"), lg) & tt[sd]), None)
        if mine:
            q = [american_to_prob(o["price"]) for o in oc]
            fair = american_to_prob(mine["price"]) / sum(q)
            out["pin_line"], out["fair_am"] = mine.get("point"), lm.american(fair)
            am = lc.get("am")
            if am is not None:
                dec = 1 + (am / 100 if am > 0 else 100 / abs(am))
                out["gap_pct"] = round((fair * dec - 1) * 100, 2)
        if out["age_s"] is None or out["age_s"] > PIN_MAX_AGE_S:
            out["why"] = (f"Pinnacle read {out['age_s']}s old (max {PIN_MAX_AGE_S}s)" if out["age_s"] is not None
                          else "Pinnacle read has no time")
            return out
        out["ok"] = True
        return out
    except Exception as ex:
        out["why"] = f"Pinnacle check error ({str(ex)[:40]})"
        return out


def lv_pin_input(al, now, mtype, side, teams):
    """SHADOW ONLY (Nov 12). The Pinnacle two-sided market for this play, normalised for line_value_ref, or {"why": ...}.
    It reads the SAME cache pin_check fills; it makes NO new network call unless LINE_VALUE_PIN_READ=1 (that flag spends
    The Odds API credits on dry runs, so it is Peter's decision). Never raises, never touches a decision."""
    try:
        lg = al["sport"]
        sk = PIN_SPORT.get(lg)
        if not sk:
            return {"why": "sport_not_on_pinnacle_feed"}
        evs = _pin_events(sk) if os.environ.get("LINE_VALUE_PIN_READ") == "1" else _PIN.get(sk)
        if not evs:
            return {"why": "pinnacle_not_cached" if os.environ.get("LINE_VALUE_PIN_READ") != "1" else "pinnacle_read_failed"}
        tt = [lm.toks(x, lg) for x in teams]
        cands_ev = [e for e in evs if all(any(t & lm.toks(n, lg) for n in (e.get("home_team"), e.get("away_team"))) for t in tt)]
        if not cands_ev:
            return {"why": "game_not_on_pinnacle"}
        if len(cands_ev) > 1:
            return {"why": f"game_ambiguous:{len(cands_ev)}"}      # e.g. a doubleheader: never guess which game
        ev = cands_ev[0]
        bk = next((b for b in ev.get("bookmakers") or [] if b.get("key") == "pinnacle"), None)
        mk = next((m for m in (bk or {}).get("markets") or [] if m.get("key") == ("totals" if mtype == "total" else "spreads")), None)
        if not mk or len(mk.get("outcomes") or []) != 2:
            return {"why": "pinnacle_market_missing"}
        oc = mk["outcomes"]
        if mtype == "total":
            mine = next((o for o in oc if str(o.get("name", "")).upper() == str(side).upper()), None)
        else:
            mine = next((o for o in oc if lm.toks(o.get("name"), lg) & tt[side]), None)
        at = _PIN_AT.get(sk)
        return {"market": {"outcomes": [{"name": o.get("name"), "point": o.get("point"), "price": o.get("price")} for o in oc],
                          "last_update": mk.get("last_update") or (bk or {}).get("last_update")},
                "mine": (mine or {}).get("name"), "book": "pinnacle",
                "read_utc": at.strftime("%Y-%m-%dT%H:%M:%SZ") if at else None, "commence_utc": ev.get("commence_time")}
    except Exception as ex:
        return {"why": f"pin_input_error:{type(ex).__name__}"}


def pin_note(pc):
    if not pc:
        return ""
    bits = [f"read {pc['age_s']}s ago" if pc.get("age_s") is not None else "read time ?"]
    if pc.get("changed_s") is not None:
        bits.append(f"last moved {pc['changed_s'] // 60} min ago")
    if pc.get("fair_am") is not None:
        bits.append(f"fair {pc['fair_am']:+d}" + (f" at {pc['pin_line']:g}" if pc.get("pin_line") is not None else ""))
    if pc.get("gap_pct") is not None:
        bits.append(f"our price vs fair {pc['gap_pct']:+.1f}%")
    return "  [Pinnacle " + ", ".join(bits) + "]"


def fair_stamp(lv):
    """Dec 4 (Peter: "Yes time stamp"; Muse's fill-stamp spec). RECORD ONLY - never read by any decision.
    Pinnacle's no-vig fair at the order/fill moment and our price's distance from it, with the BASIS stated:
      observed  - Pinnacle quoted the SAME line we bet: verdicts may read this.
      none      - Pinnacle was on another line (or unreadable): no figure. Converted (half-point walked) figures are
                  NOT produced - the Dec 4 replay showed them biased high (75% stated vs 69% won).
    Read from pin_check, which runs right before the order (taker orders fill at once; a resting bid's later fill
    keeps the order-time stamp, marked by stamp_at="order")."""
    try:
        pc, lv = (lv or {}).get("pin") or {}, lv or {}
        o = lv.get("order") or {}
        am = o.get("avg_price") if o.get("avg_price") is not None else lv.get("am")
        line = lv.get("line")
        out = {"stamp_at": "order", "fair_price_at_fill": None, "fair_basis": "none", "pct_vs_fair": None,
               "pin_line": pc.get("pin_line"), "fill_line": line, "fill_price": am, "pin_age_s": pc.get("age_s")}
        if pc.get("fair_am") is None or am is None:
            out["why"] = pc.get("why") or "no Pinnacle fair or no price"
            return out
        if line is None or pc.get("pin_line") is None or abs(float(line) - float(pc["pin_line"])) > 1e-9:
            out["why"] = "Pinnacle on a different line"
            return out
        f = american_to_prob(pc["fair_am"])
        am = float(am)
        dec = 1 + (am / 100 if am > 0 else 100 / abs(am))
        out.update(fair_price_at_fill=pc["fair_am"], fair_basis="observed", pct_vs_fair=round((f * dec - 1) * 100, 2))
        return out
    except Exception as ex:
        return {"stamp_at": "order", "fair_basis": "none", "why": f"stamp error {type(ex).__name__}"}


def ledger_row(r, run_start):
    p, e = r["play"], r.get("entry") or {}
    at = iso_t(e.get("alert_utc") or p.get("alert_utc"))
    dec = r.get("decided_utc") or run_start
    vt = iso_t(p.get("verdict_utc"))
    lv = r.get("live") or {}
    return {"key": derive_key(p) or p.get("play_key"), "source": p.get("source") or "muse", "verdict": r["verdict"],
            "reason": r.get("reason"), "alert_utc": e.get("alert_utc") or p.get("alert_utc"), "verdict_utc": p.get("verdict_utc"),
            "run_start_utc": run_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "start_utc": p.get("start_utc"),   # Nov 12: the game start, so a later audit can join settled results exactly
            # Nov 17: decided_utc used to sit INSIDE the comment above, so it was never written on any ledger row.
            "decided_utc": dec.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "latency_s": round((dec - at).total_seconds()) if at else None,
            "muse_delay_s": round((vt - at).total_seconds()) if (vt and at) else None,
            "alert_book": e.get("book_key"), "alert_price_after_fee": e.get("price_after_fee"), "alert_line": e.get("point"),
            "fill_book": r.get("book"), "fill_price_after_fee": r.get("american"), "fill_screen": r.get("shown"),
            "fill_line": r.get("take_line"),
            "grade_basis": r.get("grade_basis"),   # Nov 29: the gate's own credit/tolerance per book|line - reporting only
            "route": r.get("route"),   # Nov 17: trigger-venue-first routing actually applied (audit)
            "board_v4": p.get("board_v4"), "board_v4_gate": (BOARD_V4 if p.get("source") == "board" else None),   # Nov 17: accept/reject + evidence
            # Nov 17 (Peter, requirement 5): which price basis the board floor used on THIS row, and the raw alert
            # number beside it, so before-and-after results can be split without guessing from the commit date.
            "board_fee_basis": (e.get("fee_basis_on") if p.get("source") == "board" else None),
            "board_alert_price_raw": (e.get("alert_price_raw") if p.get("source") == "board" else None),
            # Nov 6 (Peter, $25-50k NBA forward paper test): depth at the chosen price and whether the unit fits. Logging only.
            "fill_avail": r.get("fillable"), "fill_partial": r.get("partial"), "live": bool(lv.get("go")), "live_nfl": bool(lv.get("nfl")), "live_why_not": lv.get("why"),
            "live_px_price_after_fee": lv.get("am"), "live_px_line": lv.get("line"), "live_book": lv.get("book"),
            # Nov 25 (Peter): Dogs gate version and give-back (alert after-fee vs order price after-fee, in cents;
            # the order is a limit, so a fill can only be at this price or better). Logging only.
            "k12_band": (p.get("k12_band") if p.get("source") == "12k" else None),   # Dec 6: graded band by band
            "k12_fair": (bool(p.get("k12_fair")) if p.get("source") == "12k" else None),   # Dec 9: priced at Pinnacle fair
            # Dec 11: 12K v2 - graded tier by tier and leg by leg (live_order = TAKE half, live_rest = REST half)
            "k12_v2": (bool(p.get("k12_v2")) if p.get("source") == "12k" else None),
            "k12_tier": (p.get("k12_tier") if p.get("source") == "12k" else None),
            "k12_unit": (p.get("k12_unit") if p.get("source") == "12k" else None),
            # Dec 7 (Peter): BM1's two prices and the fill tier, so FAIR_OR_BETTER and ALERT_OR_BETTER are graded apart.
            # A bid sits at max(fair, alert), so a bid fill is always FAIR_OR_BETTER.
            "bm1_alert": (p.get("bm1_hr_price") if p.get("source") == "bm1" else None),
            "bm1_fair": (p.get("bm1_fair") if p.get("source") == "bm1" else None),
            "bm1_bid": (bm1_bid_am(p) if p.get("source") == "bm1" else None),
            "bm1_best": ((list(bm1_best(r)) if bm1_best(r) else None) if p.get("source") == "bm1" else None),
            "bm1_tier": ((lv.get("bm1_tier") or ("FAIR_OR_BETTER" if (lv.get("rest") or {}).get("status") == "placed"
                                                 else None)) if p.get("source") == "bm1" else None),
            "k12_lead_min": (p.get("k12_lead_min") if p.get("source") == "12k" else None),
            "dogs_gate": (DOGS_GATE_VERSION if dogs_strict(p) else None),
            "dogs_tol_cents": (DOGS_TOL_CENTS if dogs_strict(p) else None),
            "dogs_giveback_cents": (dogs_giveback_cents(e.get("price_after_fee"), lv.get("am"))
                                    if dogs_strict(p) and lv.get("am") is not None else None),
            # Dec 5 (Peter: per-lane CLV): the LANE on every ledger row. Only 54 of 446 scored CLV rows carry one today,
            # because the lane lived in r["live"] and was never written down, so no per-lane CLV exists for the past.
            # From here every fill names its own lane, and the join stops being guesswork.
            "lane": lv.get("lane") or ("lane1" if lv.get("go") and not lv.get("lane") else None),
            "lane_unit": lv.get("unit"),
            "fair_stamp": (fair_stamp(lv) if lv.get("pin") else None),   # Dec 4: record only (see fair_stamp)
            "pin_check": lv.get("pin"),   # Nov 3: Pinnacle age / fair / our gap at the order (gap logged, never a gate)
            # Oct 27 gettable-price counter (Muse): phase-1 qualifying (coded view, ignoring Muse AGREE), ProphetX at the
            # alert price or better at check (equivalent price, same rule as live), best ProphetX price seen at the alert line
            "p1_qualifies": (agree_rules.phase1(e, True)[0] if e else None),
            "px_gettable": ((r.get("px") is not None) if r.get("books") else None),
            "px_best_after_fee": ((r.get("books") or {}).get("prophetx") or {}).get("best_price_american"),
            "px_best_line": ((r.get("books") or {}).get("prophetx") or {}).get("line"),
            "books_at_decision": books_snapshot(r),
            **lvsh.ledger_fields(r),   # Nov 12: shadow record + capture status in the EXISTING ledger (no extra email); never raises
            # Nov 11 (Peter, check 10): every venue CONSIDERED for the live order, with its raw and
            # after-fee price, the line, the depth at the threshold, and the fee basis actually
            # applied - so the routing decision can be audited after the fact rather than inferred
            # from the winner alone. Logging only; nothing here feeds a decision.
            "venues_considered": [{"book": c.get("book"), "after_fee": c.get("am"), "screen": c.get("shown"),
                                   "line": c.get("line"), "depth_at_thr": c.get("avail"), "thr": c.get("thr"),
                                   "tolerance_cents": take_tol_cents(p, c.get("book")),
                                   "maker": False}
                                  for c in (r.get("lcs") or [])],
            "fee_basis": {"model": FEE_MODEL, "taker": True,
                          "win_fee": WIN_FEE.get(lv.get("book") or r.get("book")),
                          "tol_books": list(TOL_BOOKS), "tol_cents": PX_TOL_CENTS},
            # Nov 11 (check 8): what the order-time re-read of the chosen venue found, or why it refused
            "revalidated": lv.get("reval"),
            "journaled": (lv.get("order") or {}).get("journaled"),
            "old_rule_would_block": old_rule_block(r),
            "stack_cap": stack_cap_report(r),
            "lane2": ({k: e.get(k) for k in ("label", "limit", "limit_how", "median", "market", "book_key", "hr_priced", "edge_pct",
                                              "edge_band", "lead_min", "timing", "top25")} if p.get("source") == "lane2" else None),
            # Nov 18: fee_model / fee_coef / fee_maker are added to all THREE projections. These are
            # fixed key lists, and CLAUDE.md already records this exact projection silently dropping a
            # field twice (the Nov 17 trio, then expires_utc) - a key absent here is a key the registry
            # never sees, and the grader would fall back to today's schedule without saying so.
            "live_order": dict({k: (lv.get("order") or {}).get(k) for k in ("status", "reason", "order_id", "asked_stake", "limit",
                                                                            "filled_stake", "avg_price")},
                               book=(lv.get("order") or {}).get("book") or "prophetx",
                               **fee_meta((lv.get("order") or {}).get("book") or "prophetx",
                                          maker=bool((lv.get("order") or {}).get("resting")))) if lv.get("order") else None,
            "live_rest": (dict({k: (lv.get("rest") or {}).get(k) for k in ("status", "reason", "book", "order_id", "asked_stake",
                                                                           "limit", "filled_stake", "expires_utc")},
                               **fee_meta((lv.get("rest") or {}).get("book"), maker=True))
                          if lv.get("rest") else None),
            "live_more": [dict({k: o.get(k) for k in ("status", "reason", "book", "order_id", "asked_stake", "limit",
                                                       "filled_stake", "avg_price")},
                               **fee_meta(o.get("book"), maker=bool(o.get("resting")))) for o in (lv.get("more") or [])]}


def send(subject, body):
    user, pw, to = gmail()
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(user, pw)
        s.sendmail(user, [to], msg.as_string())


JOURNAL = {"sent": 0, "failed": 0, "latch": None}
INTENT = {"open": {}}   # client_id -> row, for intents with no confirmed order. Non-empty = refuse.


def journal_intent(r, book, asked):
    """WRITE-AHEAD order record (Peter, Nov 11). The smallest fix that gives ProphetX durable
    attribution, given that the venue cannot provide it.

    MEASURED (px_live, Nov 10, 100 real trades): a ProphetX trade carries fee, id, matched_at,
    order_id, price, profit, quantity, status, strike, strike_id, winning_status. external_id is
    NOT among them, so a prefixed external_id is invisible at the point attribution happens -
    matching a settled trade back to "the bot placed this". A venue-recoverable bot id is therefore
    not available, and guessing at an undocumented orders endpoint is the Polymarket cancel mistake.

    So the record stops being a CONSEQUENCE of the order and becomes a PRECONDITION of it: this row
    is written BEFORE submitting, and the order is only submitted if the write succeeded. The
    failure mode inverts. Before: order placed, record lost, exposure untracked and unbounded across
    runs. Now: record fails -> no order at all -> nothing to track.

    If the run dies between this write and the submit, the registry already holds a row saying an
    order of this size MAY exist. bot_orders() counts it, so the next run cannot exceed its limits;
    its play key reaches LIVEKEYS, so the next run cannot repeat the bet; and because no confirmed
    row ever follows, the client_id stays in INTENT["open"] and live_guards() refuses every further
    live order until it is reconciled. Uncertain placement fails closed rather than being estimated.

    Returns (ok, client_id). Zero paid credits: Gmail SMTP only."""
    cid = uuid.uuid4().hex[:16]
    try:
        p = r.get("play") or {}
        row = {"key": p.get("play_key") or derive_key(p) or "", "source": p.get("source"),
               "intent": True, "client_id": cid,
               "decided_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "live_order": {"status": "placed", "order_id": "intent-" + cid, "book": book,
                              "asked_stake": round(float(asked or 0), 2), "filled_stake": None,
                              "client_id": cid, "intent": True}}
        # ------------------------------------------------------------------ ATOMIC CLAIM
        # Nov 12 (Peter/Muse, acceptance bar: "two simultaneous runs on the same play key produce
        # exactly one submission"). The lane-key fix closed the SEQUENTIAL duplicate - two runs five
        # minutes apart, which is what placed the same NCAAF under three times (ebe82a72, 510a30b6,
        # adade61d). It does NOT close the concurrent one: LIVEKEYS is a READ, so two overlapping
        # runs can both pass it before either writes an intent, and runs do overlap here - the
        # Nov 11 zombie run ran past its 30-minute timeout.
        #
        # registry.claim_submission() is a WRITE under the store's sha lock, so exactly one caller
        # can win a key. It existed and was never called; the only release_submission() call passed
        # an undefined `_key` and raised NameError into a bare except. Both are fixed here.
        #
        # The claim is on the LANE-STRIPPED key, so Phase 1, R1 and Board cannot each claim the same
        # underlying bet - that is the cross-lane half of the requirement, and lane_strip() is the
        # one definition every other key comparison already uses.
        #
        # FAIL CLOSED, deliberately and in both directions:
        #   - claim lost        -> another run owns this bet; submit nothing.
        #   - store unusable    -> claim_submission() RAISES ("no durable claim, no submission").
        #     Without an atomic store a concurrent duplicate cannot be prevented, so an unknown
        #     answer must block. This stops live orders when the registry is unreachable; that is
        #     the intended trade and it is loud, not silent.
        _ckey = lane_strip(row["key"]) or row["key"]
        if not _ckey:
            LOG.append(f"intent {cid}: no play key to claim - refusing")
            return False, None
        try:
            # Nov 25: a REMAINDER is the rest of the bet this run already claimed, not a new
            # bet. It claims under the first order's cid, which claim_submission() accepts as the
            # same holder; any other run still loses the key exactly as before.
            if not registry.claim_submission(_ckey, (r.get("live") or {}).get("_claim_cid") or cid):
                LOG.append(f"intent {cid}: play key already claimed by another run - refusing")
                try:
                    tg_push("DUPLICATE BLOCKED",
                            f"DUPLICATE BLOCKED: another run already holds this bet.\n{_ckey}\n"
                            f"No order was submitted by this run.")
                except Exception:
                    pass
                return False, None
        except Exception as ex:
            LOG.append(f"intent {cid}: submission claim unavailable ({str(ex)[:60]}) - refusing")
            try:
                tg_push("CLAIM UNAVAILABLE",
                        f"NO ORDER PLACED: the duplicate-submission claim could not be written "
                        f"({str(ex)[:120]}).\nWithout it a concurrent duplicate cannot be prevented, "
                        f"so the run refused.")
            except Exception:
                pass
            return False, None
        # Nov 12 (Peter, GO on the revert). The store-first suppression that lived here is GONE.
        # It sent the intent email ONLY when the private store could not confirm the row, and paid
        # for that with registry.gmail_authoritative() - a guard that made ANY registry outage stop
        # live betting, because an unreadable store cannot prove Gmail still holds every row.
        # Muse's test_registry_migration caught it: "an unreadable store falls back to Gmail".
        #
        # The trade was wrong and it was mine. Intent and void emails are ~5 a day; the volume is
        # the end-of-run ledger email. I spent a fail-closed landmine on a rounding error. Both
        # stores receive the row again, so the Gmail read-back stays a real fallback and
        # is_complete()'s invariant - "the next run is back on Gmail, which is always complete" -
        # holds as written.
        send(f"{INTENT_SUBJECT_PREFIX} {book} {cid}",
             "ORDER INTENT - written BEFORE the order is submitted. The order is submitted only if this\n"
             "row can be READ BACK from the registry, so a failure here means NO order was placed.\n"
             "If no confirmed row follows this client id, an order MAY exist at the venue: the daily stop\n"
             "counts this row, duplicate blocking holds this play, and live orders refuse until it is\n"
             "reconciled.\n\n"
             "TO CLEAR IT, once the venue shows whether the order exists, send an email to this\n"
             "address whose SUBJECT LINE begins with the two words INTENT / CLEARED (no slash) followed by\n"
             "the client id shown in this subject. Nothing this system sends ever carries that subject, so\n"
             "it cannot clear itself - which an earlier version could, because the clearing token sat in\n"
             "this very body and the search read bodies. The clearance is subject-only and manual.\n"
             "Counts only.\n\n"
             "LEDGER (machine-readable, one row per play; latency = decision time minus first alert time)\n"
             + json.dumps([row]))
        _ok, _where = intent_verified(cid, row)   # SMTP success is not storage - read it back or place nothing
        if not _ok and registry.enabled():
            try:
                # Nov 12: was release_submission(_key, cid) with _key undefined in this
                # function - a NameError swallowed by the except below, so the key was never
                # given back. The row's key is row["key"]; the claim is on its lane-stripped form.
                registry.release_submission(_ckey, cid)   # nothing was submitted: give the key back
            except Exception:
                pass
        if not _ok:
            try:
                tg_push("ORDER INTENT UNREADABLE", f"ORDER INTENT UNREADABLE: the pre-order record for {book} was sent but could not be "
                   f"read back from the registry (client id {cid}).\nNO ORDER WAS PLACED. If that row did "
                   f"store, it will hold live orders until you clear it - subject INTENT CLEARED {cid}.")
            except Exception:
                pass
            return False, None
        # intent_verified() wrote the row to the store and read it back; if it had to fall back to
        # Gmail the store may be missing this intent, so its completeness claim is dropped and the
        # next run reads Gmail, which has the row from the send() above.
        if registry.enabled() and _where != "private store":
            try:
                registry.invalidate()
            except Exception:
                pass
        LOG.append(f"intent {cid} verified from {_where}")
        return True, cid
    except Exception as ex:
        try:
            tg_push("ORDER INTENT FAILED", f"ORDER INTENT FAILED: could not store the pre-order record for {book} "
               f"({str(ex)[:120]}).\nNO ORDER WAS PLACED - the run refused rather than bet without a "
               f"durable record. Nothing is untracked.")
        except Exception:
            pass
        return False, None


def _release_claim(key, cid, why):
    """Give a claimed play key back, for a refusal that never reached the venue.

    Nov 12 (Peter/Muse). release_submission()'s own rule: the claim is cleared ONLY on a refusal
    that never reached the venue, or by Peter. So this is called from void_intent() - which is
    itself only reachable from a provably pre-submission refusal - and never from an error path,
    where the request may have landed and the claim must keep blocking retries.

    Best-effort: a failed release leaves the key claimed, which blocks a retry of this bet until
    it is reconciled. That is the safe direction, and no worse than the latch already does."""
    k = lane_strip(str(key or "")) or str(key or "")
    if not k or not cid:
        return False
    try:
        if registry.enabled():
            registry.release_submission(k, cid)
            LOG.append(f"claim released for {k} ({why})")
            return True
    except Exception as ex:
        LOG.append(f"claim release failed for {k}: {str(ex)[:50]} - it stays claimed (safe)")
    return False


def _unit_ledger_release(cid, why):
    """Release the ledger leg for an attempt the executor has PROVEN was never transmitted.

    Best-effort and silent on failure, exactly like void_intent itself: a release that does not
    land leaves the unit held, which is the safe direction - it blocks a play rather than
    allowing a second one. Never raises into the order path."""
    if _unit_ledger_mode() == "off" or not cid:
        return
    try:
        import registry as _reg
        import review_store_registry as _rs
        import review_unit_reservation as _res
        _rows = None
        try:
            _d = _reg.load()
            _rows = (_d or {}).get("orders") if _d is not None else None
        except Exception:
            _rows = None
        n = _res.release_never_submitted(_rs.RegistryStore(_reg), cid,
                                         f"void_intent: {str(why)[:120]}", rows=_rows)
        if n:
            print(f"unit ledger: released {n} never-submitted leg(s)", flush=True)
    except Exception as ex:
        print(f"unit ledger: RELEASE FAILED ({type(ex).__name__}) - the unit stays held",
              flush=True)


def void_intent(cid, book, why, key=None):
    """Resolve a write-ahead intent whose order was NEVER TRANSMITTED (Peter/Muse, Nov 12).

    THE BUG THIS FIXES. journal_intent() runs at live_order()'s top - "before the book dispatch" -
    so the intent row exists before anything knows whether the venue will even be asked. When the
    dispatch then refuses PRE-SUBMISSION (EXEC_NOVIG_SUBMIT off, ladder short of MIN_TAKE, outcome
    or market unknown, no live order code), nothing was sent, but the intent row stays unconfirmed.
    bot_orders() reads it next run, _bot_orders_finish() puts it in INTENT["open"], and live_guards()
    then refuses EVERY further live order until Peter clears it by hand. Nov 12 cost two plays that
    way (Charlotte/Phoenix UNDER, Dallas/Minnesota OVER): both intents verified into the private
    store in 0.3s, novig_place() refused them both because EXEC_NOVIG_SUBMIT defaults off, and the
    12:42 run went to "0 would go live" with the plays still in the would-bet list.

    A refused order never reached the venue, so there is nothing at the venue to reconcile - the
    ONLY case where the bot may resolve its own intent. The caller must have proof of that; see
    INTENT_VOID_PREFIX for why each voided site qualifies. status == "error" never comes here.

    Writes to BOTH stores for the same reason journal_intent does: whichever store the next run
    reads must see the resolution. Best-effort by design - a failed void leaves the latch exactly
    as it is today, which is the safe direction and no worse than before this function existed."""
    if not cid:
        return False
    ok = False
    _unit_ledger_release(cid, why)
    row = {"client_id": cid, "voided": True,
           "live_order": {"status": "void", "order_id": "intent-" + str(cid), "book": book,
                          "client_id": cid, "intent": True, "voided": True,
                          "void_why": str(why)[:200], "asked_stake": 0.0, "filled_stake": 0.0}}
    try:
        if registry.enabled():
            ok = bool(registry.put_rows([dict(row, decided_utc=datetime.now(timezone.utc)
                                              .strftime("%Y-%m-%dT%H:%M:%SZ"))]))
    except Exception as ex:
        LOG.append(f"intent void store failed {cid}: {str(ex)[:50]}")
    # Nov 12 (Peter, GO on the revert): the store-first suppression here is gone too, for the same
    # reason. BOTH stores get the void, so whichever one the next run reads sees the resolution and
    # the Gmail fallback stays complete.
    try:   # the Gmail copy, so a run that reads the mailbox sees the same resolution
        send(f"{INTENT_VOID_PREFIX} {book} {cid}",
             "ORDER INTENT VOID - the order was REFUSED BEFORE SUBMISSION, so it was never sent to\n"
             "the venue and cannot exist there. Nothing to reconcile; no action needed.\n\n"
             f"client id: {cid}\nbook: {book}\nrefusal: {str(why)[:300]}\n\n"
             "This is the bot resolving its own write-ahead record, which is permitted ONLY because\n"
             "the refusal happened before any venue call. An order that WAS or MAY HAVE BEEN sent is\n"
             "never voided this way - it still latches live orders until you clear it by hand.\n"
             "Counts only.\n\n"
             "LEDGER (machine-readable, one row per play)\n" + json.dumps([row]))
    except Exception as ex:
        LOG.append(f"intent void email failed {cid}: {str(ex)[:50]}")
    # Dec 13: the public Actions log is counts only. Ledger refusals carry dollar stakes ("stake 162.18 exceeds the
    # reserved 156.0", "have $41.20"), which reached the log verbatim on Dec 12. The email above keeps the full text.
    _pub = re.sub(r"(\$\s?|\bstake |\breserved )\d[\d,]*(\.\d+)?", r"\1<amt>", str(why))
    LOG.append(f"intent {cid} VOIDED (never transmitted): {_pub[:80]}")
    _release_claim(key, cid, "voided - never transmitted")
    return ok


def journal_latch_why():
    """Nov 11 (Peter): "if journal persistence fails, prevent further orders until reconciliation
    establishes the actual exposure."

    A failed durable row means this run holds an order the registry may not know about, so the
    bot's own exposure is UNKNOWN - and unknown exposure is the one condition this system never
    places money under (the same rule as an unreadable registry or unreadable board exposure).
    The latch blocks every further order and resting bid for the rest of the run.

    Scope, stated plainly: the latch is per-run, which is the whole window it can act in. It is
    cleared by the next run, whose bot_orders() re-reads the Gmail registry and rebuilds exposure
    from the venue ledgers - that read IS the reconciliation. If the end-of-run ledger did send,
    the order is in the registry and nothing was lost; if the run was killed first, the order is
    missing and the latch is what stopped the run adding more to an exposure it could not count."""
    return JOURNAL["latch"]


def fee_meta(book, maker=False):
    """The fee facts that applied to an order AT EXECUTION TIME, for the registry row.

    Peter, Nov 18: "For new fills, record the execution-time fee coefficient." Grading a fill on
    whatever the model says at SCORING time is wrong the moment a venue changes its schedule - a bet
    taken at 0.06 is not a bet taken at 0.095 - and the CLV ledger runs hours or days later, pinned to
    its own basis on purpose so history is not restated.

    Computed here rather than inside any order path: the order is placed and journaled in the SAME
    process and run, so the model cannot differ between the two, and this way nothing in the execution
    path changes. Recording only - no gate, cap, limit or selection reads it.

    fee_coef is None for a venue whose fee is not a coefficient of the standard form (ProphetX charges
    2% of GAINS outside NHL). None means "fall back to the venue model", NOT "no fee" - the two are
    different and the grader must not collapse them.
    """
    b = (book or "").strip().lower()
    try:
        if b in ("polymarket_us", "polymarket.us"):
            return {"fee_model": pf.MODEL, "fee_maker": bool(maker),
                    "fee_coef": (pf.maker() if maker else pf.taker())}
        if b == "kalshi":
            # TAKER only. Kalshi's maker rate is modelled CONSERVATIVELY in exchange_lag and flagged
            # open there, so recording the taker coefficient for a RESTING fill would be a confidently
            # wrong number - worse than none, because None routes the grader to the venue model that
            # knows the maker side. executor cannot import exchange_lag (it imports executor), so this
            # defers rather than copies the number: one fee table, not a seventh literal.
            return {"fee_model": "fixed" if not maker else "maker_unverified",
                    "fee_maker": bool(maker), "fee_coef": None if maker else bc.TAKER_COEF["kalshi"]}
        if b in ("novig", "novig.us"):
            # Dec 28: a pre-game TAKE has paid 0.03 since Dec 1 (sharp_monitor.NOVIG_TAKER); a resting fill pays none.
            return {"fee_model": "fixed", "fee_maker": bool(maker), "fee_coef": 0.0 if maker else 0.03}
        if b == "prophetx":
            return {"fee_model": "px_trade_fee", "fee_maker": bool(maker), "fee_coef": None}
    except Exception:
        pass
    return {"fee_model": "unknown", "fee_maker": bool(maker), "fee_coef": None}


def journal_order(r, lo, is_rest=False, cid=None):
    """Nov 11 (Peter, crash-safe order logging). Write ONE durable registry row the moment an order
    is placed, instead of only at the end of the run.

    The bot-order registry is the LEDGER block inside the run's 'Bets LIVE:' email, and that email
    is sent when the run finishes. An order placed at minute 8 of a 30-minute run that is then
    killed - which the Nov 10 timeout did, mid-pass - never reaches the registry at all. Two
    consequences, both real money: today_result() cannot attribute the order, so the DAILY STOP
    UNDERCOUNTS; and the play key never reaches LIVEKEYS, so the next run can place the SAME bet
    again. CLAUDE.md records this as a correctness risk rather than a lost run.

    The row is written in the EXACT shape bot_orders() already parses - subject prefixed
    'Bets LIVE:' plus a 'LEDGER (machine-readable' JSON array - so there is no second registry and
    no second parser (the ledger is extracted with rfind + raw_decode; do not invent another way).
    bot_orders() now counts each order id once, so this row and the end-of-run row for the same
    order cannot double-count its money.

    Best-effort by design: an order that ALREADY EXISTS at the venue must never be undone or
    retried because logging failed, so this never raises into the order path. A failure is LOUD -
    silence would restore exactly the defect this closes."""
    oid, book = lo.get("order_id"), (lo.get("book") or "prophetx")
    try:
        p = r.get("play") or {}
        _now = datetime.now(timezone.utc)
        _e = r.get("entry") or {}
        _at = iso_t(_e.get("alert_utc") or p.get("alert_utc"))
        row = {"key": p.get("play_key") or derive_key(p) or "",
               "source": p.get("source"), "journal": True,
               "decided_utc": _now.strftime("%Y-%m-%dT%H:%M:%SZ"),
               # Nov 17 (Project 3 fill-rate audit): the three fields a journal-only order was missing. Logging only.
               "start_utc": p.get("start_utc"),
               "alert_price_after_fee": _e.get("price_after_fee"),
               "latency_s": round((_now - _at).total_seconds()) if _at else None,
               ("live_rest" if is_rest else "live_order"): {
                   "status": "placed", "order_id": oid, "book": book,
                   "asked_stake": lo.get("asked_stake") if lo.get("asked_stake") is not None else lo.get("asked"),
                   "filled_stake": lo.get("filled_stake"), "avg_price": lo.get("avg_price"),
                   "limit": lo.get("limit"), "resting": bool(is_rest or lo.get("resting")),
                   # Nov 18 (Peter: "383.7 still resting until None"). This projection dropped
                   # expires_utc, and for a resting bid the journal row is the one the registry
                   # keeps - so the cutoff was absent from the record the notification reads, and
                   # every resting-bid message printed "until None". rest_bid stamps expires_utc on
                   # the dict passed in here, so one key was all that was missing. A readback of
                   # both live orders at Kalshi confirmed the venue held the correct expiry, so
                   # this was a reporting hole, not lost exposure - but a cutoff you cannot see is
                   # a cutoff you cannot check, which is why it read as an exposure risk.
                   # The Nov 17 note above records the same class of omission being fixed once
                   # already; expires_utc was missed that round.
                   "expires_utc": lo.get("expires_utc"),
                   # Nov 26 (Peter, live-feed integrity): submit and venue-answer times. Logging only.
                   "submitted_utc": lo.get("submitted_utc"), "answered_utc": lo.get("answered_utc"),
                   # Nov 11: resolves the write-ahead intent row and makes the money count once
                   "client_id": cid or (r.get("live") or {}).get("client_id"), "intent": False,
                   # Nov 18: the execution-time fee, so the CLV ledger grades this fill on the
                   # coefficient that actually applied and never on today's schedule.
                   **fee_meta(book, maker=bool(is_rest or lo.get("resting")))}}
        send(f"Bets LIVE: order journal {book} {oid}",
             "ORDER JOURNAL - one durable registry row, written the moment this order was placed, so a run\n"
             "killed before its end-of-run ledger cannot lose this order from the registry (daily-stop\n"
             "attribution and duplicate blocking both read that registry). The end-of-run ledger repeats\n"
             "this order; bot_orders() counts each order id once. Counts only - no amounts beyond the stake\n"
             "the registry already needs.\n\n"
             "LEDGER (machine-readable, one row per play; latency = decision time minus first alert time)\n"
             + json.dumps([row]))
        # Nov 11: the same row into the private store. If that write fails the store is no longer
        # known-complete, so its completeness marker is cleared and the next run reads Gmail, which
        # still has this row from the send() above. A dropped store write therefore costs speed, not
        # correctness. Never raises into the order path: the order already exists at the venue.
        if registry.enabled():
            try:
                if not registry.put_rows([row]):
                    registry.invalidate()
            except Exception as ex2:
                LOG.append(f"registry order write failed: {str(ex2)[:50]}")
                try:
                    registry.invalidate()
                except Exception:
                    pass
        JOURNAL["sent"] += 1
        return True
    except Exception as ex:
        JOURNAL["failed"] += 1
        # LATCH: no further orders this run. Exposure is now unknown, and unknown exposure never places.
        JOURNAL["latch"] = (f"{book} order {oid} is placed but its durable registry row did not send "
                            f"({str(ex)[:80]})")
        try:   # LOUD: without this row a kill loses the order from the registry
            tg_push("ORDER JOURNAL FAILED", f"ORDER JOURNAL FAILED: {book} order {oid} is PLACED but its durable registry row did not "
               f"send ({str(ex)[:120]}).\nIf this run is killed before its ledger email, the daily stop will "
               f"undercount this order and another lane could repeat the bet. Check the ledger email.")
        except Exception:
            pass
        return False


def main():
    now = datetime.now(timezone.utc)
    # Nov 11: the PERF block accounted for 88s of a 982s run - 894 seconds were outside all seven
    # instrumentation points, which is 11x the largest thing being measured. These brackets cover
    # main()'s own phases so the dark time has somewhere to land. Measurement only, never a gate.
    # Nov 12 (Peter: "unnecessary authentication"). main() dialled, authenticated and selected a
    # mailbox unconditionally. With Muse off and manual holds served from the store, the common
    # pass now needs no Gmail at all, so that login was 1.8s of a 3.5s measured total spent
    # proving we could reach a mailbox we never read. _LazyIMAP opens on FIRST USE, which is the
    # same proxy live_guards already uses, so already_handled() and the Gmail fallback still get a
    # real connection the moment either actually needs one - and a failed open still propagates
    # there, so fail-closed is unchanged.
    with perf("imap open"):
        M = _LazyIMAP()
    with perf("read verdicts (Gmail)"):
        _phase("main() start -> imap open")
        plays = read_verdicts(M) if SOURCE in ("muse", "both") else []
        _phase("verdicts read (Gmail)")
    # Nov 13 (Peter, item 1: "verify the GO has been DURABLY processed and that a restart cannot
    # resurrect the old STOP"). stop_state() is what writes a command into the latch, and it used to
    # run only at ORDER TIME - inside preflight(), reached only when a play exists. So Peter's GO at
    # 13:30:55Z sat unprocessed through every candidate-free pass while the latch still read the
    # Nov 12 STOP. Once that GO aged out of ntfy's ~12h window the latched STOP would have returned
    # and paused the bot again, hours after he believed he had resumed it.
    #
    # Processing it once per run makes the command durable within one schedule tick. It is a READ
    # plus, at most, one small latch write; it gates nothing here - preflight() remains the only
    # thing that decides whether an order may go out.
    try:
        with perf("switch state (ntfy + latch)"):
            _sw, _ = px_live.stop_state()
        LOG.append(f"switch: {_sw or 'no command'}"
                   + (f" [{px_live.PAUSE.get('kind')}]" if px_live.PAUSE.get("kind") else ""))
    except Exception as _sx:
        LOG.append(f"switch state unreadable: {str(_sx)[:50]}")
    # Nov 12 (Peter): store-first. The bracket keeps its name so PERF stays comparable across the
    # switch, but it no longer implies Gmail was touched - LOG says which source answered.
    with perf("read manual notes (Gmail)"):
        manual_holds(M)
        _phase("manual notes read")
    with perf("rule_plays"):
        rplays = rule_plays(now) if SOURCE in ("rules", "both") else []
    with perf("board_plays"):
        bplays = board_plays(now)   # Nov 3: Lane 3 (board NBA totals)
    try:   # Nov 11: R1 live lane (non-Top-25 college, read from alerts.json; muted alerts included). Never lets R1 stop a run.
        with perf("r1_plays"):
            r1plays = r1_plays(now)
    except Exception as ex:
        LOG.append(f"r1 unavailable: {str(ex)[:60]}")
        r1plays = []
    try:   # Nov 22 (Peter): NCS - NCAAB spreads on Kalshi, board v3 PLAY conditions. Ships OFF.
        with perf("ncs_plays"):
            ncsplays = ncs_plays(now)
    except Exception as ex:
        LOG.append(f"ncs unavailable: {str(ex)[:60]}")
        ncsplays = []
    try:   # Nov 23 (Peter): DOGS - liquidity underdogs, $25-50k print, no sharp tag. Ships OFF.
        with perf("dogs_plays"):
            dogsplays = dogs_plays(now)
    except Exception as ex:
        LOG.append(f"dogs unavailable: {str(ex)[:60]}")
        dogsplays = []
    try:   # Nov 4: Lane 2 (Muse registration 3:48 PM) - dry run only, no live path exists for these plays
        with perf("lane 2 candidates"):
            import clv_ledger as _cl
            l2plays = [dict(p, play_key="lane2|" + (derive_key(p) or ""))   # Nov 4 fix: Lane 2 rows need their own play_key
                       for p in lane2.plays(now, load_feed(), lane2.markets(_cl, now)) if derive_key(p)]
    except Exception as ex:
        LOG.append(f"lane 2 unavailable: {str(ex)[:60]}")
        l2plays = []
    # one Gmail search PER CANDIDATE play - with dozens of candidates across five lanes this is the
    # prime suspect for the unmeasured time, so it is counted and the call count is printed
    dogsplays = dogs_no_gmail(dogsplays, "dedupe")   # Nov 23 (Peter): a DOGS candidate never causes a Gmail search
    try:   # Nov 28 (Peter): 12K - NFL, three-book $12k ML depth, spread played. Ships OFF.
        with perf("k12_plays"):
            k12plays = k12_plays(now)
    except Exception as ex:
        LOG.append(f"12k unavailable: {str(ex)[:60]}")
        k12plays = []
    try:   # Dec 6 (Peter): BM1 - Board + Move, at Pinnacle fair or better. Ships OFF.
        with perf("bm1_plays"):
            bm1plays = bm1_plays(now)
    except Exception as ex:
        LOG.append(f"bm1 unavailable: {str(ex)[:60]}")
        bm1plays = []
    _cand = plays + rplays + bplays + r1plays + ncsplays + dogsplays + k12plays + bm1plays + l2plays
    with perf("handled_pids (one Gmail search)", n=len(_cand)):
        _seen = handled_pids(M, _cand)
        _phase("dedupe resolved")
    SEEN["tok"] = _seen   # live_play_alert() reads the xrty tokens from here to suppress re-alerts
    new = [p for p in _cand if not already_handled(M, p, _seen)]
    try:   # Dec 6 (Peter): BM1 bids follow fair - the next round of each ended bid. Its own "|rest|r<n>" claim is the
        # duplicate guard, so a round is never filtered as "handled" by an earlier round's record.
        with perf("bm1 re-posts"):
            new = new + bm1_reposts(now)
    except Exception as ex:
        LOG.append(f"bm1 re-posts unavailable: {type(ex).__name__}")
    with perf("imap close"):
        M.close()          # the proxy's own close: a never-opened connection is not dialled to shut it
    feed = load_feed()
    # wake time: this run's start vs the newest SENT alert (Oct 26; counts/seconds only in the public log)
    sent_ts = [iso_t(a.get("alert_utc")) for a in feed if a.get("sent_to_phone") and iso_t(a.get("alert_utc"))]
    newest = max(sent_ts) if sent_ts else None
    wake_s = (now - newest).total_seconds() if newest and now - newest < timedelta(minutes=30) else None
    trig = os.environ.get("GITHUB_EVENT_NAME", "local")
    # Before anything else this run: pull any Polymarket US resting bid that has reached T-30.
    # It goes here, ahead of the new-order work, because a bid past T-30 is live money sitting on
    # the book after the point Peter said it must be off - that takes priority over placing more.
    # Its own try/except is inside the function; a sweep failure must not stop the run.
    try:
        with perf("pmus rest sweep (T-30 money off the book)"):
            pmus_rest_sweep(now)
            _phase("pmus rest sweep")
    except Exception as ex:
        print(f"PM US sweep call failed: {str(ex)[:60]}")
    print(f"Verdict plays seen (2 days): {len(plays)}; coded-rule alerts: {len(rplays)}; new: {len(new)}")
    if wake_s is not None:
        # Dec 8 (Peter/Muse asked about "957s" and "987s"): this number is the AGE of the newest sent alert when the run
        # started, whatever started the run. Over 2 minutes it is not a wake delay - that alert already had its own run
        # within seconds, and this run came from the timer or another lane's start - so the line now says so.
        if wake_s <= 120:
            print(f"Wake: run started {wake_s:.0f}s after the newest sent alert (trigger: {trig})")
        else:
            print(f"Wake: not started by a new alert (newest sent alert {wake_s:.0f}s old; trigger: {trig})")
    if not new:
        # Nov 11: this early return skipped the whole report block, so a run with nothing to do
        # printed NO PERF and NO registry line - and those are exactly the cheap, frequent runs
        # whose timings are most readable, since nothing else happens in them. The 15:50 run took
        # 4.5 minutes to conclude "new: 0" and said nothing about where that went. Counts and
        # seconds only, safe for the public log.
        # nothing is waiting on this run, so cost here delays no order. The watchdog MUST still run
        # on this path: it flags a qualifying play with no Muse verdict, and that is precisely the
        # case where the play was already handled and `new` is empty. Moving it off the pre-order
        # path must not mean skipping it on the common run.
        watchdog_once(now, plays, rplays, feed)
        fill_reports()
        # Nov 12 (Peter, Priority 1): the IDLE exit path re-stamps too. This is the path the
        # executor takes on most runs, and leaving it out is what let the token claim expire
        # between candidate runs and sent every candidate pass back to Gmail for dedupe.
        touch_claims()
        print(perf_report())
        log_report()   # Nov 12 (Peter, item 3): LOG had 49 writers and no reader
        try:
            import registry as _rg
            print(_rg.selftest())
        except Exception as _ex:
            print(f"registry selftest unavailable: {str(_ex)[:60]}")
        return
    lo = int(now.timestamp() * 1000)
    hi = int((now + timedelta(days=3)).timestamp() * 1000)
    try:
        with perf("novig catalog"):
            evs, mks = bc.novig_catalog(lo, hi)
    except Exception:
        evs, mks = [], []
    evs_by = {e["eventId"]: e for e in evs}
    mks_by_event = {}
    for mk in mks:
        mks_by_event.setdefault(mk.get("eventId"), []).append(mk)
    MD["c"].clear(); MD["hit"] = MD["miss"] = 0   # one cache per run, never across runs
    MKT["evs"], MKT["mks"] = evs_by, mks_by_event   # Nov 11: revalidate() re-reads Novig through this map
    # Dec 10 (Peter: "GO", item 2 - speed): EARLY PROBE PREFETCH. The probe used to start only after the venue positions
    # read and the guards (~11 s), and only when 2+ plays were new - so a lone BM1 flag waited for both and was then
    # probed serially (Nashville -270: ProphetX 16.8 s inside a 100 s flag-to-order). The same warm-only evaluate() now
    # starts HERE, in the background, for every new play, and is joined before the Nov 11 parallel prefetch below.
    # Positions are not read yet, so it passes pos, taken and held as None: it can only fill the per-run MD price cache.
    # The serial loop still decides every play with the real positions, the real conflict check and its own ordering,
    # and the order itself still prices from a fresh venue read (revalidate bypasses MD). Results are discarded.
    _early_tp, _early = None, []
    if new:
        def _warm_early(p):
            try:
                evaluate(p, now, evs_by, mks_by_event, None, None, None)
            except Exception:
                pass   # warming only: the serial pass handles real failures
        _early_tp = ThreadPoolExecutor(max_workers=PREFETCH_WORKERS)
        _early = [_early_tp.submit(_warm_early, p) for p in new]
    # Nov 12 (Peter): time all FOUR reads SEPARATELY, entry to exit - waits, retries, cache access
    # and network calls included. `positions read (first attempt)` measured 378.6s as ONE number on
    # run 43298427494 while every per-call venue counter came back under a second, so the bracket
    # could not say which venue was holding the run open. These four are the whole parallel block,
    # so the slowest one IS the 378.6s. Measurement only: same calls, same order, same results.
    with perf("positions read (first attempt)"), ThreadPoolExecutor(max_workers=4) as tp:   # Oct 31: all 4 position reads at the same time
        f_nv = tp.submit(_timed_pos("novig", novig_positions))
        f_h = {b: tp.submit(_timed_pos(b, fn)) for b, fn in (("kalshi", positions.kalshi_positions), ("prophetx", positions.px_positions),
                                              ("polymarket_us", positions.pmus_positions),
                                              ("tracker", positions.tracker_positions))}   # Dec 6: Peter's open bets (Muse tracker)
        pos = f_nv.result()
        held = {b: f.result() for b, f in f_h.items()}   # Kalshi / ProphetX / Polymarket US open positions (read-only)
    for _b, _s in sorted(POSW.items(), key=lambda kv: -kv[1]):
        print(f"  positions: {_s:7.1f}s for {_b} (whole function: waits, retries, cache, network)", flush=True)
    # ProphetX already records its own sub-timings and they have never been PRINTED - the counter
    # existed and we were blind to it, which is the same way the 378.6s hid inside one bracket.
    # Only the COUNT/SECOND keys. WHY's own comment reserves it for the private email because its
    # other entries are free-form exception text; these two are seconds and strike counts, which is
    # what the public log is allowed to carry.
    for _k in ("prophetx_walk_s", "prophetx_timing"):
        if positions.WHY.get(_k):
            print(f"  positions: prophetx {_k} = {positions.WHY[_k]}", flush=True)
    if (positions.STATS.get("prophetx") or {}):
        print(f"  positions: prophetx stats = {positions.STATS['prophetx']}", flush=True)
    if pos is None or any(v is None for v in held.values()):   # one immediate retry before holding anything
        # Nov 11: the retry used to re-read each failed venue SERIALLY, so three unreadable books
        # cost the sum of their latencies on top of the 5s settle. The first attempt has always
        # been parallel; the retry now matches it. Same reads, same fail-closed outcome - a venue
        # still unreadable after this is still "blind" and still places nothing.
        with perf("positions retry (after 5s)"):
            time.sleep(5)
            retry = {"kalshi": positions.kalshi_positions, "prophetx": positions.px_positions,
                     "polymarket_us": positions.pmus_positions, "tracker": positions.tracker_positions}
            need = [b for b, v in held.items() if v is None]
            with ThreadPoolExecutor(max_workers=4) as tp:
                f_nv2 = tp.submit(novig_positions) if pos is None else None
                f_r = {b: tp.submit(retry[b]) for b in need}
                if f_nv2 is not None:
                    pos = f_nv2.result()
                for b, f in f_r.items():
                    held[b] = f.result()
    blind = (["Novig"] if pos is None else []) + [BOOK_NAME[b] for b, v in held.items() if v is None]
    POSITIONS_BLOCK["venues"] = list(blind)   # Dec 17: read by live_order()/rest_bid() for EVERY order path
    POSITIONS_BLOCK["why"] = ""
    # Nov 12: the next mark down was labelled "positions read (venues) + settle" but spanned 175
    # lines - the Novig catalogue, this read, the retry, live_guards and the probe prefetch - so its
    # 440.1s was read as the position read when only the 378.6s PERF bracket was. Split here, so the
    # four venue reads own their number and the guards own theirs.
    _phase("venue positions read (4 in parallel) + retry")
    # Oct 29 (Muse): when a book's positions can't be read and a LIVE-eligible play (phase-1, Muse AGREE) is waiting,
    # re-read every 60 s inside this run (up to 4 min - the runs queue behind each other, so not longer), and push an
    # escalation at ~3 min naming the play and the book so it can be placed by hand while the number is live.
    # Unreadable still means no order (fail closed).
    if blind:
        # Nov 11 (Peter, "GO. Implement the blind-loop replacement"): the 4-minute in-run polling
        # loop is GONE. It slept 60s up to four times hoping a venue recovered, and only pushed the
        # escalation at the ~3-minute mark - so it cost up to 240s PER PASS (measured at 138s/175s
        # in run 43070374073) and told Peter last.
        #
        # Replaced by: one parallel first attempt, one parallel retry after 5s (both above), then
        # stop. Healthy venues keep being evaluated, every play is still routed and alerted, and the
        # escalation fires IMMEDIATELY - three minutes earlier than before, which is three more
        # minutes to place by hand while the number is live.
        #
        # EXPOSURE IS NEVER ASSUMED ZERO. An unreadable venue means total exposure is unverifiable,
        # and unverifiable exposure blocks EVERY new live order for the run (live_guards + the
        # px_live/book_live exposure setters below), whatever the other three venues say. The
        # trade, accepted knowingly: a venue that blips and recovers within 60-240s used to let
        # this run place its play and now does not - it waits for the next scheduled run, which is
        # minutes away. Nothing is placed blind either way.
        why = "; ".join(f"{BOOK_NAME[b]}: {positions.WHY.get(b, '?')}" for b, v in held.items() if v is None)
        if pos is None:
            why += ("; " if why else "") + f"Novig: {(_NVERR.get('why') or '?').strip(' |')[:80]}"
        POSITIONS_BLOCK["why"] = why
        p1 = []
        for p in new:
            e1 = feed_entry(p, load_feed()) if p.get("source") != "rules" else None
            if e1 and agree_rules.phase1(e1, True)[0]:
                p1.append(p)
        # Nov 11 (Peter: "if it happens 5 times in a row then telegram me"): a venue that blips for
        # one run and recovers is noise - the run placed nothing, which is the safe outcome, and
        # the next run rechecks minutes later. A venue that stays blind IS worth a message. So the
        # summary is held until BLIND_STREAK_AT consecutive runs, then repeats every that many.
        #
        # This silences NOTHING that matters on its own: when a live-eligible play is held, the
        # per-play HELD path below pushes it immediately, deduped on held_tok, and this summary is
        # sent too. Quiet only ever means "blind, and nothing was waiting to place".
        #
        # Fail-safe: an uncountable streak (store unwritable) NOTIFIES. Going quiet because the
        # bookkeeping broke is the one outcome worth avoiding.
        streak = None
        try:
            streak = registry.bump_streak("positions_blind") if registry.enabled() else None
        except Exception as ex:
            LOG.append(f"blind streak uncountable, notifying: {str(ex)[:40]}")
        _held_already = [p for p in p1 if prior_hold(p) is not None]   # Nov 12 (Peter): not waiting to be placed
        p1 = [p for p in p1 if p not in _held_already]
        if p1 or streak is None or streak % BLIND_STREAK_AT == 0:
            push(f"POSITIONS UNREADABLE: {', '.join(blind)}",
                 f"Can't read your open bets on {', '.join(blind)} ({why[:160]}).\n"
                 + (f"{streak} runs in a row.\n" if streak and streak >= BLIND_STREAK_AT else "")
                 + f"Exposure cannot be verified, so NO new live orders this run on ANY venue"
                 + (f"; {len(p1)} live-eligible play(s) held. " + MANUAL_HANDOFF
                    if p1 else ". No live-eligible play is waiting.")
                 + (f" {len(_held_already)} other play(s) already held from your earlier order(s) - nothing to place."
                    if _held_already else "")
                 + "\nThe next scheduled run rechecks normally.")
        else:
            print(f"positions blind, run {streak} of {BLIND_STREAK_AT} - no push yet, nothing held")
        # No per-play push here: the per-play HELD path further down already sends one, deduped on
        # held_tok so it cannot repeat every run. Pushing again from here would double-notify, and
        # "prevent duplicate phone notifications for the same event" is a standing rule.
        print(f"positions blind: {', '.join(blind)} - exposure unverifiable, no live orders this run; "
              f"{len(p1)} live-eligible play(s) held")   # counts only
    elif registry.enabled():
        registry.reset_streak("positions_blind")   # every venue readable: the streak is over
    _phase("blind handling")
    if px_live.LIVE and new:
        live_guards()   # Oct 30: load the ledger registry FIRST, so LIVEKEYS blocks a second live order on a play
    _phase("live guards (exposure)")
    if _early_tp is not None:   # Dec 10: the early prefetch (above) has been running since the Novig catalogue
        with perf("probe prefetch (early, joined)", n=len(_early)):
            for _f in _early:
                try:
                    _f.result()
                except Exception:
                    pass
            _early_tp.shutdown(wait=True)
    # Nov 11 (Peter, "finish this"): PARALLEL PROBE PREFETCH. probe alert line measured 107.2s
    # across 21 plays - 5.1s each - and is the largest item left on the critical path now that the
    # registry read is 6s and the blind positions loop is gone.
    #
    # Pruning probes was proven UNSAFE earlier today (half_point 0.01427 -> 0.01526 flips the pick
    # from 226.5 to 227.5), so nothing is removed and no price is recomputed. Instead evaluate() is
    # run once per play CONCURRENTLY, purely to warm the per-run MD cache, and the real serial loop
    # below then runs unchanged against cache hits.
    #
    # WHY A PREFETCH AND NOT A PARALLEL MAIN LOOP: the serial loop's ORDER carries "first side
    # stays" (taken_now) and LIVEKEYS sequencing, so reordering it would change which side of a
    # game wins a conflict. The loop is left exactly as it was.
    #
    # SAFE BECAUSE: evaluate() has no side effects beyond MD and PERF (asserted by test); taken is
    # passed as None so not one Gmail conflict search runs here; every result is DISCARDED and only
    # the cache survives; and MD is already bypassed at order time, so order pricing still comes
    # from a fresh venue read. ProphetX is unaffected either way - _PX_PACE holds a global lock at
    # 1 request/1.1s across parallel checks, which also makes PX the floor this cannot beat.
    if len(new) > 1:
        def _warm(p):
            try:
                evaluate(p, now, evs_by, mks_by_event, pos, None, held)
            except Exception:
                pass   # the serial pass handles real failures; this only warms the cache
        with perf("probe prefetch (parallel, cache warm)", n=len(new)), \
                ThreadPoolExecutor(max_workers=PREFETCH_WORKERS) as tp:
            list(tp.map(_warm, new))
    results, taken_now = [], set()
    RUN["results"] = results   # Dec 7: read by after_run() for held DOGS triggers decided this run
    _phase("probe prefetch (parallel)")
    M2 = imap_open()
    _phase("imap2 open")

    # Nov 11: taken() ran ONE UNBOUNDED X-GM-RAW search PER PLAY - the fourth instance of the
    # pattern already fixed in read_manual, already_handled and both fill reporters. evaluate()
    # calls it exactly once per play, with opposite_key(p), so every token it will ever ask for is
    # known up front and is resolved in ONE bounded batched search here.
    #
    # Bounded to HANDLED_DAYS, the same window the dedupe and the order registry use: a side taken
    # inside the period that can still matter is found, and games here start within hours of an
    # alert.
    new = dogs_no_gmail(new, "side-taken check")   # the store answers below, or DOGS plays leave this run
    _wp_ask = {wp(ok) for p in new if (ok := opposite_key(p))}
    _wp_from_store = False
    if registry.enabled() and _wp_ask:
        try:
            if registry.tokens_complete():
                _have = registry.token_set()
                _wp_hit, _wp_from_store = {t for t in _wp_ask if t in _have}, True
        except Exception as ex:
            LOG.append(f"token store unreadable for taken(), using Gmail: {str(ex)[:50]}")
    if not _wp_from_store:
        with perf("taken(): opposite-side check (one batched search)", n=len(_wp_ask), rollup=True):
            _wp_hit = sent_tokens(M2, sorted(_wp_ask), days=HANDLED_DAYS) if _wp_ask else set()

    def taken(k):   # this run, or any earlier WOULD PLACE / PLACED entry
        # Nov 8: strict, for the same reason as already_handled. This is "first side stays": a
        # failed search returning [] reads as "the side is free" and the bot takes the opposite
        # side of a position it already holds. Raise rather than guess - sent_tokens() raises on a
        # failed search or fetch, exactly as gsearch_strict did.
        if k in taken_now:
            return True
        tok = wp(k)
        if tok in _wp_ask:
            return tok in _wp_hit      # answered by the batched search above
        # a key the precompute did not cover must NEVER fall through as "free": ask for it.
        return bool(gsearch_strict(M2, f"newer_than:{HANDLED_DAYS}d {tok}"))
    for p in new:
        try:
            ent = feed_entry(p, feed) or {}
            if ent:
                fs = agree_rules.first_side(ent, feed, live_only=True)
                if fs:   # coded fix 2 (Oct 26) + Nov 2 (Peter): only an earlier LIVE-ELIGIBLE sent alert keeps the first side
                    ft = iso_t(fs.get("alert_utc"))
                    results.append({"play": p, "pid": pid(p["play_key"]), "verdict": "SKIP", "entry": ent,
                                    "reason": f"CONFLICT: opposite side of an earlier sent alert ({fs.get('bet')}, "
                                              f"{ft.astimezone(lm.ET).strftime('%a %I:%M %p ET') if ft else '?'}) - first side stays"})
                    continue
            if p.get("source") == "rules" and p["rules"]["verdict"] != "AGREE":
                d = p["rules"]
                results.append({"play": p, "pid": pid(p["play_key"]), "verdict": "SKIP",
                                "reason": f"rules gate {d['gate']}: {d['reason']}"})
                continue
            if ent.get("floor_line") is not None and p.get("floor_line") is None and p.get("source") != "bm1":
                # Dec 13 (Peter "2 yes", Muse: LAC@SAS Under 220.5 carried floor 222 from an EARLIER alert on the game): a BM1
                # play's floor is its OWN flag line (the Nov 11 rule in evaluate), never another alert's.
                p = dict(p, floor_line=ent["floor_line"])   # Oct 31: the alert's bet-only-at line (hard floor)
            with perf("evaluate (per play)", rollup=True):
                r = evaluate(p, now, evs_by, mks_by_event, pos, None if p.get("source") in ("rules", "lane2") else taken, held)
            r["entry"] = ent
            if p.get("source") == "lane2":   # Nov 4: Lane 2 - priced and logged like any dry-run play; NEVER live (Peter "no live play")
                r["entry"] = ent = p.get("lane2_entry") or {}
                r["live"] = {"go": False, "lane": "lane2", "why": [f"Lane 2 is dry-run only (Peter Nov 4) - {p['rules']['reason']}"]}
            elif p.get("source") == "board":   # Lane 3: its own live decision (never the phase-1 filter), own record
                r["entry"] = ent = p.get("board_entry") or {}
                trigger_first(r, ent)
                lk = derive_key(p) or p["play_key"]
                why = [] if BOARD_LIVE else ["board lane not switched on (EXEC_BOARD_LIVE)"]
                if BOARD_V4 and (p.get("board_v4") or {}).get("ok") is not True:   # V4: no confirmation = no bet (fail closed)
                    why.append(f"Board V4: {(p.get('board_v4') or {}).get('why') or 'confirmation not verified'} - V3 signal logged, not bet")
                if manual_hold(lk):
                    why.append(f"{manual_hold(lk)} with Peter's manual bet (Bets manual note)")
                if lk in LIVEKEYS or any(same_bet(lk, k) for k in LIVEKEYS):
                    why.append("a live order or resting bid was already sent for this bet (another lane)")
                if any(opp_bet(lk, k) for k in LIVEKEYS):
                    why.append("CONFLICT: the other side of this game was already bet (first side stays)")
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    lc = r["lc"]
                    lr, lw = live_stake(lc["shown"], BOARD_UNIT)   # $200 to win (board pilot), never Lane 1's $300
                    g_ok, g_why = board_gate(lr, lk)   # board-only cap and daily risk limit; fail closed
                    if not g_ok:
                        why.append(g_why)
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    r["live"] = {"go": True, "book": lc["book"], "risk": lr, "to_win": lw, "am": lc["am"], "shown": lc["shown"],
                                 "line": lc["line"], "partial": lc["avail"] < lr, "px": lc, "ids": lc.get("ids") or {},
                                 "nfl": False, "lane": "board", "unit": BOARD_UNIT}
                elif not why:
                    r["live"] = {"go": False, "lane": "board", "why": ["no live book has the alert number or better"
                                                                        if r["verdict"] == "WOULD PLACE" else (r.get("reason") or "skipped")]}
                else:
                    r["live"] = {"go": False, "lane": "board", "why": why}
            elif p.get("source") == "r1":   # R1 lane: its own live decision (never the phase-1 filter), own $200 unit and daily limit
                r["entry"] = ent = p.get("r1_entry") or {}
                trigger_first(r, ent)
                lk = derive_key(p) or p["play_key"]
                why = [] if R1_LIVE else ["R1 lane not switched on (EXEC_R1_LIVE)"]
                if manual_hold(lk):
                    why.append(f"{manual_hold(lk)} with Peter's manual bet (Bets manual note)")
                if lk in LIVEKEYS or any(same_bet(lk, k) for k in LIVEKEYS):
                    why.append("a live order or resting bid was already sent for this bet (another lane)")
                if any(opp_bet(lk, k) for k in LIVEKEYS):
                    why.append("CONFLICT: the other side of this game was already bet (first side stays)")
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    lc = r["lc"]
                    lr, lw = live_stake(lc["shown"], R1_UNIT)   # $200 to win, never Lane 1's $300
                    g_ok, g_why = r1_gate(lr, lk)
                    if not g_ok:
                        why.append(g_why)
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    r["live"] = {"go": True, "book": lc["book"], "risk": lr, "to_win": lw, "am": lc["am"], "shown": lc["shown"],
                                 "line": lc["line"], "partial": lc["avail"] < lr, "px": lc, "ids": lc.get("ids") or {},
                                 "nfl": False, "lane": "r1", "unit": R1_UNIT}
                elif not why:
                    r["live"] = {"go": False, "lane": "r1", "why": ["no live book has the alert number or better"
                                                                    if r["verdict"] == "WOULD PLACE" else (r.get("reason") or "skipped")]}
                else:
                    r["live"] = {"go": False, "lane": "r1", "why": why}
            elif p.get("source") == "ncs":   # NCS lane: own live decision, own $200 unit, own daily limit
                r["entry"] = ent = p.get("ncs_entry") or {}
                trigger_first(r, ent)
                lk = derive_key(p) or p["play_key"]
                why = [] if NCS_LIVE else ["NCS lane not switched on (EXEC_NCS_LIVE)"]
                if manual_hold(lk):
                    why.append(f"{manual_hold(lk)} with Peter's manual bet (Bets manual note)")
                if lk in LIVEKEYS or any(same_bet(lk, k) for k in LIVEKEYS):
                    why.append("a live order or resting bid was already sent for this bet (another lane)")
                if any(opp_bet(lk, k) for k in LIVEKEYS):
                    why.append("CONFLICT: the other side of this game was already bet (first side stays)")
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    lc = r["lc"]
                    lr, lw = live_stake(lc["shown"], NCS_UNIT)   # $200 to win, never Lane 1's $300
                    g_ok, g_why = ncs_gate(lr, lk)
                    if not g_ok:
                        why.append(g_why)
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    r["live"] = {"go": True, "book": lc["book"], "risk": lr, "to_win": lw, "am": lc["am"], "shown": lc["shown"],
                                 "line": lc["line"], "partial": lc["avail"] < lr, "px": lc, "ids": lc.get("ids") or {},
                                 "nfl": False, "lane": "ncs", "unit": NCS_UNIT}
                elif not why:
                    r["live"] = {"go": False, "lane": "ncs", "why": ["no live book has the alert number or better"
                                                                     if r["verdict"] == "WOULD PLACE" else (r.get("reason") or "skipped")]}
                else:
                    r["live"] = {"go": False, "lane": "ncs", "why": why}
            elif p.get("source") == "12k":   # 12K lane: own live decision, own $200 unit, own daily limit
                # Peter, 28 Nov. Mirrors the NCS branch exactly, so the four lane branches cannot
                # drift. nfl=True because this lane is NFL by definition (k12_qualifies requires
                # league NFL), and that flag drives the NFL-specific notification path.
                r["entry"] = ent = p.get("k12_entry") or {}
                trigger_first(r, ent)
                lk = derive_key(p) or p["play_key"]
                why = [] if K12_LIVE else ["12K PAUSED (the original 12K is disabled; only v2 runs)" if K12_PAUSED
                                           else "12K lane not switched on (EXEC_12K_LIVE)"]
                if manual_hold(lk):
                    why.append(f"{manual_hold(lk)} with Peter's manual bet (Bets manual note)")
                if lk in LIVEKEYS or any(same_bet(lk, k) for k in LIVEKEYS):
                    why.append("a live order or resting bid was already sent for this bet (another lane)")
                if any(opp_bet(lk, k) for k in LIVEKEYS):
                    why.append("CONFLICT: the other side of this game was already bet (first side stays)")
                # Dec 11: 12K v2 - the position is the play's tier unit; the TAKE leg is half of it, the REST leg the
                # other half at Pinnacle fair, and the daily cap is charged for the WHOLE position up front.
                _v2 = bool(p.get("k12_v2"))
                _U = float(p.get("k12_unit") or K12_UNIT) if _v2 else K12_UNIT
                _fair_am = ent.get("price_after_fee")
                _v2x = {}
                # Dec 12: NHL is resting-only; NFL follows K12_V2_NFL_MODE (default take_then_rest)
                _nhl = k12_league(p) == "NHL"
                _rest_only = _v2 and ((_nhl and K12_V2_REST_ONLY) or (not _nhl and K12_V2_NFL_MODE == "rest_only"))
                _ttr = _v2 and not _rest_only and not _nhl and K12_V2_NFL_MODE == "take_then_rest"
                if _v2 and _nhl and not _rest_only:
                    why.append("12K v2 NHL is resting-only (EXEC_12K_V2_REST_ONLY is off) - fail closed")
                if _v2:
                    try:
                        _rest_r = live_stake(int(_fair_am), _U if (_rest_only or _ttr) else _U / 2.0)[0]
                        _v2x = {"k12_v2": True, "k12_tier": p.get("k12_tier"), "unit": _U, "rest_risk": _rest_r}
                        if _ttr:
                            _v2x["k12_ttr"] = True
                    except Exception:
                        why.append("12K v2: Pinnacle fair unreadable - fail closed")
                # Dec 12 (Peter): a fresh Pinnacle quote is required at the moment of EVERY v2 order, take or bid
                _fq = iso_t(p.get("k12_fair_utc"))
                if _v2 and not why and (not _fq or (datetime.now(timezone.utc) - _fq).total_seconds() / 60.0
                                        > K12_FAIR_MAX_AGE_AT_BID_MIN):
                    why.append(f"12K v2: Pinnacle quote older than {K12_FAIR_MAX_AGE_AT_BID_MIN:g} min at the order "
                               f"(or unreadable) - nothing placed this run, re-priced next run")
                if _rest_only:
                    # no take leg: the whole unit rests at fair, and the cap is charged the full resting risk now
                    if not why:
                        g_ok, g_why = k12_gate(_v2x["rest_risk"], lk, k12_league(p))
                        if not g_ok:
                            why.append(g_why)
                    r["live"] = (dict({"go": False, "lane": "12k", "k12_rest_only": True,
                                       "why": ["12K v2 REST ONLY: no take - resting bid at Pinnacle fair, full unit"]}, **_v2x)
                                 if not why else {"go": False, "lane": "12k", "why": why})
                    if _nhl and K12_NHL_PAPER:
                        # Dec 17 (Peter): every production rule above ran unchanged; a play that would have rested
                        # becomes a PAPER bid (recorded, no notification), and nothing can reach a venue. Paper must not
                        # depend on the master switch: if the ONLY refusal is EXEC_12K_LIVE being off, the same remaining
                        # gates (fresh Pinnacle quote, caps, loss stop) are applied here and the bid is recorded as paper.
                        _master = {"12K PAUSED (the original 12K is disabled; only v2 runs)",
                                   "12K lane not switched on (EXEC_12K_LIVE)"}
                        _pw = [w for w in why if w not in _master]
                        if why and not _pw and _v2x:
                            if (not _fq or (datetime.now(timezone.utc) - _fq).total_seconds() / 60.0
                                    > K12_FAIR_MAX_AGE_AT_BID_MIN):
                                _pw.append("stale Pinnacle quote")
                            else:
                                _g_ok, _g_why = k12_gate(_v2x["rest_risk"], lk, k12_league(p))
                                if not _g_ok:
                                    _pw.append(_g_why)
                        if (r["live"].get("k12_rest_only") or (why and not _pw and _v2x)) \
                                and not r["live"].get("why", [""])[0].startswith("12K v2 NHL PAUSED"):
                            k12_nhl_paper_record(r, lk, _v2x)
                        r["live"] = dict({"go": False, "lane": "12k", "k12_paper": True,
                                          "why": [K12_NHL_PAPER_WHY] + [w for w in (r["live"].get("why") or [])
                                                                        if not str(w).startswith("12K v2 REST ONLY")]}, **_v2x)
                elif not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    lc = r["lc"]
                    lr, lw = live_stake(lc["shown"], (_U if _ttr else _U / 2.0) if _v2 else K12_UNIT)   # v2 ttr: the whole unit
                    # take_then_rest: the position is never more than ONE unit (take + the remainder resting at fair), so the
                    # cap is charged the larger of the take risk and the full unit at fair; split: take half + rest half
                    _gate_r = (max(lr, _v2x["rest_risk"]) if _ttr else (lr + _v2x["rest_risk"])) if _v2 else lr
                    g_ok, g_why = k12_gate(_gate_r, lk, k12_league(p))
                    if not g_ok:
                        why.append(g_why)
                if _rest_only:
                    pass   # r["live"] already decided above: a resting bid or a refusal, never a take
                elif not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    r["live"] = dict({"go": True, "book": lc["book"], "risk": lr, "to_win": lw, "am": lc["am"], "shown": lc["shown"],
                                      "line": lc["line"], "partial": lc["avail"] < lr, "px": lc, "ids": lc.get("ids") or {},
                                      "nfl": True, "lane": "12k", "unit": K12_UNIT}, **_v2x)
                elif not why:
                    r["live"] = dict({"go": False, "lane": "12k", "why": ["no live book has the alert number or better"
                                                                           if r["verdict"] == "WOULD PLACE" else (r.get("reason") or "skipped")]},
                                     **_v2x)
                else:
                    r["live"] = {"go": False, "lane": "12k", "why": why}
            elif p.get("source") == "bm1":   # BM1 lane (Dec 6): own live decision, own $100 unit, own daily limit
                # Peter, Dec 6. Mirrors the 12K branch line for line so the lane branches cannot drift. Dec 7 (Peter,
                # 8:23 AM): the alert number in bm1_entry is Hard Rock's ALERT price - the floor - so "WOULD PLACE" means
                # a live book is at the alert price or better after fees, and the BEST one is taken (trigger_first keeps
                # best-price order: "pinnacle" is no live venue). Nothing taken -> a Novig bid at max(fair, alert).
                r["entry"] = ent = p.get("bm1_entry") or {}
                trigger_first(r, ent)
                lk = derive_key(p) or p["play_key"]
                # Dec 6 (Peter: bids follow fair). A RE-POST round (bm1_reposts) is a Novig BID ONLY. Dec 7 (Peter: "same
                # rules all the way to 5 minutes before the start"): a first decision takes, hands off or bids at any lead
                # down to 5 minutes - no 60-minute bid-only zone for BM1.
                _round = int(p.get("bm1_round") or 0)
                _rest_only = bool(_round)
                why = [] if BM1_LIVE else ["BM1 lane not switched on (EXEC_BM1_LIVE)"]
                if BM1_LIVE and bm1_manual_sent(p):
                    why.append("BM1: already sent to Peter as a MANUAL PLAY at Hard Rock - the bot does not bet it")
                if manual_hold(lk):
                    why.append(f"{manual_hold(lk)} with Peter's manual bet (Bets manual note)")
                # A re-post round follows its OWN earlier BM1 bid, which is why this key is in LIVEKEYS. bm1_reposts only
                # builds a round when every order on file for this bet (and every same-bet spelling) is BM1's own.
                if not _round and (lk in LIVEKEYS or any(same_bet(lk, k) for k in LIVEKEYS)):
                    why.append("a live order or resting bid was already sent for this bet (another lane)")
                if any(opp_bet(lk, k) for k in LIVEKEYS):
                    why.append("CONFLICT: the other side of this game was already bet (first side stays)")
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc") and not _rest_only:
                    lc = r["lc"]
                    lr, lw = live_stake(lc["shown"], bm1_unit(p))   # to win the BM1 unit (300 totals, 100 NHL ML); the unit risked at plus
                    g_ok, g_why = bm1_gate(lr, lk)
                    if not g_ok:
                        why.append(g_why)
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc") and not _rest_only:
                    r["live"] = {"go": True, "book": lc["book"], "risk": lr, "to_win": lw, "am": lc["am"], "shown": lc["shown"],
                                 "line": lc["line"], "partial": lc["avail"] < lr, "px": lc, "ids": lc.get("ids") or {},
                                 "nfl": p.get("sport") == "NFL", "lane": "bm1", "unit": bm1_unit(p),
                                 "bm1_tier": bm1_tier(_am_dec(lc["am"]), p)}   # Dec 7: which side of fair
                elif not why and r["verdict"] == "WOULD PLACE" and _rest_only:
                    # its own reason, never "no live book has it": a bot book MAY be at fair here; the rule bids instead
                    r["live"] = {"go": False, "lane": "bm1", "bm1_rest_only": True,
                                 "why": [f"BM1 bid only (re-post round {_round}): "
                                         f"rests on Novig at Pinnacle's fair, never below the alert price"]}
                elif not why:
                    r["live"] = {"go": False, "lane": "bm1", "why": ["no live book has the alert number or better"
                                                                      if r["verdict"] == "WOULD PLACE" else (r.get("reason") or "skipped")]}
                else:
                    r["live"] = {"go": False, "lane": "bm1", "why": why}
                r["live"]["bm1_round"] = _round
                # Dec 6 (Peter): no bot book at the alert price or better (Dec 7 floor), but Hard Rock is at fair -> HIS play. The bot does not rest a Novig bid
                # (that could double him), and the alert says plainly that he must place it. First decision only: a
                # re-post round follows a bid the bot already made.
                _lw = r["live"].get("why") or []
                # Dec 7 (Peter, answering "Hard Rock below fair, no bot venue at the alert price": "Manual play at alert
                # price"): ONLY Hard Rock qualifies -> his play at the alert price, whatever Hard Rock is vs fair; no bid.
                # Before it is sent, the order store must have been read this run (BM1["known"]): that read is what put
                # every bot order and fill on file into LIVEKEYS, and any of them on this bet, either side, already
                # stopped this branch above. Unread -> held, never a manual play that could double a bot order.
                if (BM1_LIVE and not _round and not r["live"].get("go") and r.get("books") is not None
                        and (_lw == ["no live book has the alert number or better"]
                             or (r.get("verdict") == "SKIP" and str(r.get("reason") or "").startswith("price:")
                                 and _lw == [r.get("reason")]))):
                    if not BM1.get("known"):
                        r["live"] = {"go": False, "lane": "bm1",
                                     "why": ["BM1: the bot's order store is unreadable, so no MANUAL PLAY can be sent "
                                             "(it could double a bot order) - fail closed, retried next pass"]}
                    else:
                        r["live"] = {"go": False, "lane": "bm1", "bm1_manual": True,
                                     "why": ["BM1: no bot book at the alert price or better - MANUAL PLAY sent to Peter"]}
                        if bm1_once("m", p):
                            bm1_alert(p, "manual", r=r)
            elif p.get("source") == "dogs":   # DOGS lane: own live decision, own $100 unit, own daily limit
                r["entry"] = ent = p.get("dogs_entry") or {}
                trigger_first(r, ent)
                dogs_route(r)   # Nov 23 (Peter): trigger venue first, then Novig - no third venue
                lk = derive_key(p) or p["play_key"]
                why = [] if DOGS_LIVE else ["DOGS lane not switched on (EXEC_DOGS_LIVE)"]
                if manual_hold(lk):
                    why.append(f"{manual_hold(lk)} with Peter's manual bet (Bets manual note)")
                if lk in LIVEKEYS or any(same_bet(lk, k) for k in LIVEKEYS):
                    why.append("a live order or resting bid was already sent for this bet (another lane)")
                if any(opp_bet(lk, k) for k in LIVEKEYS):
                    why.append("CONFLICT: the other side of this game was already bet (first side stays)")
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    lc = r["lc"]
                    lr, lw = live_stake(lc["shown"], DOGS_UNIT)   # $100 pilot unit, never another lane's
                    g_ok, g_why = dogs_gate(lr, lk)
                    if not g_ok:
                        why.append(g_why)
                if not why and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    r["live"] = {"go": True, "book": lc["book"], "risk": lr, "to_win": lw, "am": lc["am"], "shown": lc["shown"],
                                 "line": lc["line"], "partial": lc["avail"] < lr, "px": lc, "ids": lc.get("ids") or {},
                                 "nfl": False, "lane": "dogs", "unit": DOGS_UNIT}
                elif not why:
                    r["live"] = {"go": False, "lane": "dogs", "why": ["no live book has the alert number or better"
                                                                     if r["verdict"] == "WOULD PLACE" else (r.get("reason") or "skipped")]}
                else:
                    r["live"] = {"go": False, "lane": "dogs", "why": why}
            elif ent and (p.get("source") != "rules" or RULES_LIVE):   # phase-1 live tag (Oct 30: coded AGREE goes live too)
                trigger_first(r, ent)
                ok, why = agree_rules.phase1(ent, True)   # totals unders NBA/NCAAF/NFL + NCAAF overs (Nov 3/Nov 4); spreads paper. See agree_rules.PHASE1
                lk = derive_key(p) or p["play_key"]
                if ok and lk in MUSE_DISAGREE:
                    ok, why = False, ["Muse DISAGREE (veto)"]
                elif ok and manual_hold(lk):
                    ok, why = False, [f"{manual_hold(lk)} with Peter's manual bet (Bets manual note)"]
                elif ok and lk in LIVEKEYS:
                    ok, why = False, ["a live order or resting bid was already sent for this play"]
                elif ok and any(opp_bet(lk, k) for k in LIVEKEYS):   # Nov 3 (Peter 2:51 PM): first side stays, any lane
                    ok, why = False, ["CONFLICT: the other side of this game was already bet (first side stays)"]
                elif ok and L1_NBA_UNDERS_PAPER and l1_nba_under(p):   # Dec 18 (Peter): paused - paper only
                    ok, why = False, [L1_NBA_UNDERS_PAPER_WHY]
                if ok and r["verdict"] == "WOULD PLACE" and r.get("lc"):
                    lc = r["lc"]
                    lr, lw = live_stake(lc["shown"])
                    r["live"] = {"go": True, "book": lc["book"], "risk": lr, "to_win": lw, "am": lc["am"], "shown": lc["shown"],
                                 "line": lc["line"], "partial": lc["avail"] < lr, "px": lc, "ids": lc.get("ids") or {},
                                 "nfl": (ent.get("sport") or "").upper() == "NFL"}
                elif ok:
                    r["live"] = {"go": False, "why": ["no live book has the alert number or better"
                                                      if r["verdict"] == "WOULD PLACE" else (r.get("reason") or "skipped")]}
                else:
                    r["live"] = {"go": False, "why": why}
            if r.get("live") and only_lane_why(r):   # Dec 24 (Peter): one lane only - no go, no rest, no LIVE PLAY notice
                r["live"] = {"go": False, "lane": lane_of(r), "why": [only_lane_why(r)]}
            if r["verdict"] == "WOULD PLACE" and blind and (r.get("live") or {}).get("go"):
                # Oct 30 (Muse): HOLD only live-eligible phase-1 plays; a paper play (e.g. grade C) stays a paper WOULD PLACE
                # can't see what's already held on every book: hold, retry next run, alert the phone once
                r = dict(r, verdict="HELD", reason="positions unreadable on " + ", ".join(blind))
                dk = derive_key(p) or p["play_key"]
                if not dogs_strict(p) and not gsearch(M2, held_tok(dk)):   # DOGS: held without the Gmail lookup or the push
                    _ph = prior_hold(p)   # Nov 12 (Peter): say so when the journal already shows this play
                    if _ph is not None:
                        push("Held - you already hold this: " + (p.get("bet") or "")[:50],
                             f"{p.get('sport')} {p.get('game')}\nCouldn't check your open bets on {', '.join(blind)}, "
                             f"so no new orders. You already hold this play from your {_ph + ' ' if _ph else ''}order - "
                             "nothing to place by hand.")
                    else:
                        push("Bet held: " + (p.get("bet") or "")[:60],
                             f"{p.get('sport')} {p.get('game')}\nCouldn't check your open bets on {', '.join(blind)}. "
                             "No in-run retry loop (removed Nov 11): the next scheduled run, about 5 min, re-reads and retries "
                             "while the price is there. " + MANUAL_HANDOFF)
            if r["verdict"] == "WOULD PLACE" and (r.get("live") or {}).get("go"):   # Nov 3: price check at the order
                pc = pin_check(p, r["live"], datetime.now(timezone.utc))
                r["live"]["pin"] = pc
                if not pc["ok"]:
                    r["live"] = {"go": False, "lane": r["live"].get("lane"), "pin": pc,
                                 "why": [f"price check: {pc['why']} - live order skipped (Peter Nov 3)"]}
            if r["verdict"] == "WOULD PLACE" and (r.get("live") or {}).get("go"):
                # Nov 12 (Peter): a play that fails a STATIC gate is never announced as a LIVE PLAY.
                # Those gates are decidable from the alert entry alone, so announcing a stake and
                # retracting it one message later was telling him about a bet that was never
                # placeable. The ORDER OUTCOME notification is unchanged and still mandatory -
                # refuse() sends it - because silence after an alert is what made him place the
                # Nov 11 Lakers/Bucks Under by hand. live_order() re-checks the same function, so
                # skipping the alert never skips the gate.
                _sr = static_refusal(r)
                if _sr:
                    with perf("live_order (static refusal, no alert)"):
                        r["live"]["order"] = refuse(r, _sr)
                else:
                    try:   # Nov 11 (Peter): EVERY live play alerts, all three lanes, before the order
                        live_play_alert(r)
                    except Exception as ex:
                        # Nov 13 (Peter, item 6): a failed pre-submission alert must be VISIBLE.
                        # It still never blocks the order - an order is money, a notification is
                        # not - but it now reaches LOG, which every run prints, instead of only
                        # stdout where it was easy to miss.
                        LOG.append(f"PRE-SUBMISSION ALERT FAILED (order still proceeds): {str(ex)[:60]}")
                        print(f"live play alert FAILED: {str(ex)[:80]}", flush=True)
                    with perf("live_order (revalidate + intent + submit)"):
                        r["live"]["order"] = live_order(r)
                with perf("live_remainder (next venue)"):
                    r["live"]["more"] = live_remainder(r)   # Oct 28: $200 total per play across venues
                LIVEKEYS.add(derive_key(p) or p["play_key"])
            if rest_wanted(r):   # Oct 28 (Peter): nothing filled at the number -> rest a bid until 30 min before the start
                with perf("rest_bid"):
                    r["live"]["rest"] = rest_bid(r)
                LIVEKEYS.add(derive_key(p) or p["play_key"])
            if p.get("source") == "bm1" and BM1_LIVE and not p.get("bm1_round"):   # Dec 6 (Peter): every BM1 trigger is told, plainly
                try:
                    _blv = r.get("live") or {}
                    _o = _blv.get("order") or {}
                    # Dec 7 (Peter: "never leave me guessing"): a take the venue confirmed as ZERO filled, with no bid
                    # after it, still gets its NO PLAY. An unknown fill counts as placed (its own report follows).
                    _placed = _o.get("status") == "placed" and not (
                        _o.get("fills_read") is True and not _o.get("sent_to_runner") and not (_o.get("filled_stake") or 0)
                        and not any(_got(x) > 0 for x in (_blv.get("more") or [])))
                    _rest = _blv.get("rest") or {}
                    if not _placed and _rest.get("status") != "placed" and not _blv.get("bm1_manual"):
                        _why = (_rest.get("reason") or "; ".join(str(w) for w in (_blv.get("why") or []))
                                or str(r.get("reason") or ""))
                        # A transient refusal (blind run, unreadable exposure, STOP) is retried next pass while the
                        # flag is fresh, so it is not announced as NO PLAY. Everything else is told, once.
                        _transient = any(t in _why.lower() for t in ("unknown", "unreadable", "blind", "held:",
                                                                      "fail closed", "stop", "paused"))
                        _st9 = iso_t(p.get("start_utc"))
                        if (_o.get("status") == "placed" and not _o.get("sent_to_runner") and BM1.get("known")
                                and _st9 and datetime.now(timezone.utc) < _st9):
                            # Dec 7 (Peter: "MAKE IT SAY MANUAL"): the venue CONFIRMED the take empty (a read zero, not
                            # an unknown) and no bid followed - his manual play at the alert price. The order store
                            # was read this run, so any other bot order or fill on the bet already stopped this branch.
                            if bm1_once("m", p):
                                bm1_alert(p, "manual", r=r, status=(
                                    f"MANUAL PLAY - the bot's order on {BOOK_NAME.get(_blv.get('book'), _blv.get('book') or '?')} "
                                    f"did not fill (the venue confirmed nothing matched) and no bid followed, so only Hard "
                                    f"Rock is left. The bot has no fill and no open order on this game."))
                        elif _why and not _transient and bm1_once("n", p):
                            bm1_alert(p, "none", _why[:160], r=r)
                        elif _why and _transient and bm1_once("t", p):
                            # Dec 7 (Peter: "never suppress the Telegram alert because of pricing, exposure or execution
                            # restrictions"): a hold is told once too; the bot still retries while the flag is fresh.
                            bm1_alert(p, "held", _why[:160], r=r)
                except Exception as _bex:
                    LOG.append(f"BM1 outcome alert failed: {type(_bex).__name__}")
            # Nov 27 (Peter): charge this play to its lane NOW, so the next play in THIS pass is gated
            # against the real figure. One call, placed after all three paths (take, remainder, rest)
            # have run, so a take plus a remainder leg plus a resting bid is ONE unique play with its
            # legs' COMBINED exposure - not three plays, and not one leg's worth. It never raises: a
            # failure to charge must not take down a run that has already placed money, and the next
            # pass rebuilds the figure from the ledger anyway.
            try:
                _charged = lane_consume(p, r)
                if _charged:
                    # Dec 10: no dollar figure - LOG is printed in the public Actions log.
                    LOG.append(f"lane charge: {derive_key(p) or p['play_key']}")
            except Exception as _lex:
                LOG.append(f"IN-RUN LANE CHARGE FAILED ({type(_lex).__name__}) - the next play this "
                           f"pass is gated on the run-start figure only")
            results.append(r)
            if (r["verdict"] == "WOULD PLACE" or ((r.get("live") or {}).get("rest") or {}).get("status") == "placed") \
                    and derive_key(p) and p.get("source") not in ("rules", "board", "r1", "lane2", "ncs", "dogs", "12k", "bm1"):
                taken_now.add(derive_key(p))
        except Exception as ex:
            results.append({"play": p, "pid": pid(p["play_key"]), "verdict": "SKIP", "reason": f"error: {str(ex)[:100]}"})
            # Nov 23 (Peter: "failures requiring STOP"). An error here used to be a SKIP row in the dry-run email only -
            # a shared-ledger refusal, an unreadable exposure store or any crash on a live play reached no phone.
            # With live on, every such error now goes to Telegram AND ntfy. A notifier can never change the outcome.
            if px_live.LIVE:
                try:
                    tg_push(f"{src_tag(p)}LIVE PLAY ERROR - check, STOP if unsure",
                            f"{src_tag(p)}{(p.get('bet') or '')[:60]} ({p.get('sport') or ''})\n"
                            f"{type(ex).__name__}: {str(ex)[:160]}\nThe order state for this play may be incomplete - check the venue.")
                except Exception as _nx:
                    LOG.append(f"live play error alert failed: {type(_nx).__name__}")
        results[-1]["decided_utc"] = datetime.now(timezone.utc)
    _phase("evaluate + order work (all lanes)")
    for _r in results:   # Dec 10 (Peter, item 6: "actual flag-to-order latency"): BM1 only, seconds only
        try:
            _p, _o = _r.get("play") or {}, ((_r.get("live") or {}).get("order") or {})
            if _p.get("source") == "bm1" and _o:
                _at, _dt = iso_t(_p.get("alert_utc")), _r.get("decided_utc")
                _dt = iso_t(_dt) if isinstance(_dt, str) else _dt
                if _at and _dt:
                    print(f"BM1 flag-to-order: {round((_dt - _at).total_seconds())}s (order {_o.get('status')}"
                          + (", re-post round" if _p.get("bm1_round") else "")
                          + (", sent to the home PC" if _o.get("sent_to_runner") else "") + ")")
        except Exception as _lx:
            print(f"BM1 latency line skipped: {type(_lx).__name__}")
    if wake_s is not None:
        print(f"  ALERT -> DECISION: {wake_s + (time.time() - _PHT0):.1f}s total "
              f"({wake_s:.0f}s alert-to-run-start + {time.time() - _PHT0:.1f}s in-run to the order decision)",
              flush=True)
    imap_close(M2)
    _phase("imap2 close")
    if not lane_decisions_record(results, now):   # Dec 16: counts only in the log
        print("lane decisions: NOT recorded this run (registry unreadable or write failed)")
    nw = sum(1 for r in results if r["verdict"] == "WOULD PLACE")
    when = now.astimezone(lm.ET).strftime('%a %b %d %I:%M %p ET')
    # Nov 18 (Peter): this header was a HARDCODED string - "LIVE ON for phase 1 ...; everything else is a
    # dry run" printed whenever px_live.LIVE was true, whatever the other lanes were doing. It was written
    # when Phase 1 was the only live lane and was never updated when R1 and Board went live, the same
    # staleness rest_wanted's docstring carried. So every run email has been telling Peter his R1 and Board
    # money was a dry run while those lanes placed real orders - and it is why a reader of these emails
    # (including me, 18 Nov) concluded R1 might not be live. The LANES block below already reads the
    # per-lane flags; the header now reads the same ones instead of asserting from memory.
    _lanes_on = [nm for nm, on, unit in (("Phase 1", px_live.LIVE, LIVE_UNIT),
                                         (("Board v4" if BOARD_V4 else "Board v3"), BOARD_LIVE, BOARD_UNIT),
                                         ("R1", R1_LIVE, R1_UNIT),
                                         ("NCS", NCS_LIVE, NCS_UNIT),
                                         ("DOGS", DOGS_LIVE, DOGS_UNIT),
                                         ("12K", K12_LIVE, k12_display_unit()[0]),
                                         ("BM1", BM1_LIVE, BM1_UNIT)) if on]
    _lanes_off = [nm for nm, on, _u in (("Phase 1", px_live.LIVE, 0),
                                        (("Board v4" if BOARD_V4 else "Board v3"), BOARD_LIVE, 0),
                                        ("R1", R1_LIVE, 0),
                                        ("NCS", NCS_LIVE, 0),
                                        ("DOGS", DOGS_LIVE, 0),
                                        ("12K", K12_LIVE, 0),
                                        ("BM1", BM1_LIVE, 0)) if not on]
    body = [(f"LIVE: {', '.join(_lanes_on)} (phase 1 ${LIVE_UNIT:.0f} to win, board ${BOARD_UNIT:.0f}, "
             f"R1 ${R1_UNIT:.0f}, NCS ${NCS_UNIT:.0f}, DOGS ${DOGS_UNIT:.0f}, 12K {k12_display_unit()[1]}; best price on {', '.join(BOOK_NAME.get(b, b) for b in LIVE_BOOKS)})"
             + (f"; DRY RUN: {', '.join(_lanes_off)}" if _lanes_off else "")
             + f" ({when})" if _lanes_on
             else f"DRY RUN - nothing was bet ({when})"), ""]
    places = [r for r in results if r["verdict"] == "WOULD PLACE"]
    helds = [r for r in results if r["verdict"] == "HELD"]
    skips = [r for r in results if r["verdict"] not in ("WOULD PLACE", "HELD")]
    if helds:
        body.append(f"HELD - retrying next run ({len(helds)})")
        body += [f"  - {r['play'].get('bet')}  ({r['play'].get('sport')} {r['play'].get('game')}): couldn't check your open "
                 f"bets on {', '.join(blind)}; it will try again in 10 minutes." for r in helds]
        body.append("")
    golive = [r for r in results if (r.get("live") or {}).get("go")]
    body.append(f"WOULD GO LIVE - phase 1, ${LIVE_UNIT:.0f} to win, best live book ({len(golive)})")
    body += [f"  - {bet_text(r, r['live']['line'], r['live']['shown'])} on {BOOK_NAME.get(r['live'].get('book', 'prophetx'), 'ProphetX')}: risk {money(r['live']['risk'])} to win "
             f"{money(r['live']['to_win'])}  ({r['play'].get('sport')} {r['play'].get('game')})"
             + order_note(r['live'].get('order'))
             + "".join(f" + {BOOK_NAME.get(o.get('book'), o.get('book'))}" + order_note(o) for o in (r['live'].get('more') or []))
             + ("  [partial: not all of it at this price]" if r["live"]["partial"] else "")
             + pin_note(r["live"].get("pin"))
             + ("  [NFL: tagged for the dry run; in/out decided at the pre-live review]" if r["live"].get("nfl") else "")
             for r in golive] or ["  - none this run"]
    near = [r for r in results if r.get("live") and not r["live"]["go"] and len(r["live"].get("why") or []) == 1]
    if near:
        body.append("  (missed phase 1 on one condition: "
                    + "; ".join(f"{r['play'].get('bet')} - {r['live']['why'][0]}" for r in near) + ")")
    body.append("")
    if places:
        body.append(f"WOULD BET ({len(places)})")
        body += [plain(r) for r in places]
        body.append("")
    if skips:
        body.append(f"SKIPPED ({len(skips)})")
        body += [plain(r) for r in skips]
        body.append("")
    if pos is None:
        body += [f"Note: couldn't check your Novig positions this run ({_NVERR['why']}). Bets are held and retried next run.", ""]
    if any(v is None for v in held.values()):
        body += ["Note: positions not checked on " + ", ".join(BOOK_NAME[b] for b, v in held.items() if v is None)
                 + " this run (after one retry). Bets are held and retried next run.", ""]
    body += ["", "-" * 60, "DETAILS (for Muse)",
             f"Unit {money(UNIT)}: + money risks the unit, - money risks to win it. Prices after fees. Routing: every line within "
             "1 point on every book converted to its equivalent price at the alert line (half point from live ladders); best "
             "equivalent wins, ties to the better line; -130 cap on the price taken. Novig positions: "
             + (f"checked ({_NVERR.get('src', 'cloud read')})" if pos is not None else "unavailable") + "; " + positions.status_line(held) + ".", ""]
    for r in results:
        body.append(fmt(r))
        if r.get("books"):
            body += book_lines(r)
        body.append("")
    body += [f"Wake: this run started {wake_s:.0f}s after the newest sent alert (trigger: {trig})." if wake_s is not None
             else f"Wake: no sent alert in the last 30 min (trigger: {trig}).", ""]
    q = [r for r in results if r.get("entry") and agree_rules.phase1(r["entry"], True)[0]]
    if q:
        g = [r for r in q if r.get("px") is not None]
        body += [f"Gettable check (phase-1 qualifying this run, coded view): {len(q)} qualifying; ProphetX at the alert price "
                 f"or better at check: {len(g)}; not gettable: {sum(1 for r in q if r.get('books') and r.get('px') is None)}.", ""]
    body += [lane2.summary_line(), ""]   # Nov 4: Lane 2 counts (private email; dollars never in the public log)
    body += [lane_report(results), ""]   # Nov 11: per-lane counts and exposure, Board v3 and R1 separate
    # Nov 22 (Peter, approved): counts-only Board non-conversion histogram. Reporting only - it
    # reads decisions already made and returns strings. Both the private body and the PUBLIC log
    # get the same counts; no identifier, price, stake or balance is in them.
    _bh = board_refusal_histogram(results)
    if _bh:
        body += _bh + [""]
        LOG.extend(_bh)
    try:
        # Nov 11: teach the store this run's tokens BEFORE the email goes out, so a crash between
        # the two cannot leave the registry claiming completeness while missing them. A failed
        # write clears the token marker, and the next run reads Gmail - which has them from the
        # email below - rather than trusting an incomplete store.
        try:
            if registry.enabled() and not registry.put_tokens(run_tokens(results)):
                registry.invalidate_tokens()
            elif registry.enabled():
                # Nov 12 (Peter): the token write above is a CONFIRMED PUT - _commit returns True only on 200/201 -
                # so at this point this run's tokens are durably stored, independent of the ledger email below.
                # Re-stamp the completeness claim so the NEXT run's handled_pids() can use the store instead of
                # Gmail. touch_tokens_complete() only refreshes a claim that is ALREADY valid for the window; it
                # cannot create one, so a failed backfill or an invalidate still sends the next run to Gmail.
                # FRESH_MIN is unchanged at 12 minutes.
                touch_claims()
        except Exception as _ex:
            LOG.append(f"token write failed: {str(_ex)[:50]}")
            try:
                registry.invalidate_tokens()
            except Exception:
                pass
        # AFTER every order, never before: these gate nothing (Nov 11). The watchdog moved here
        # from the pre-order path for the same reason - its own email says "This blocks nothing -
        # Muse is a veto, so only a DISAGREE stops a play", and read_verdicts() already loaded
        # those vetoes before any evaluation. Measured at 4.8-24.1s.
        watchdog_once(now, plays, rplays, feed)
        _phase("watchdog (post-order)")
        fill_reports()
        _phase("fill reports (post-order, non-gating)")
        body += [perf_report(), ""]   # Nov 11: where the run's time actually went
        print(perf_report())          # and in the public log, counts/seconds only
        log_report()                  # Nov 12 (Peter, item 3): LOG had 49 writers and no reader
        # Nov 11 (Peter, "b2"): the private-GitHub store proves itself against the real API while
        # bot_orders() is still reading Gmail, so a broken transport cannot stop him betting. Its
        # read time is the number to compare with the 79s Gmail registry read. Counts only, no
        # amounts: safe for the public log. Never allowed to affect the run.
        try:
            import registry as _rg
            _st = _rg.selftest()
            body += [_st, ""]
            print(_st)
        except Exception as _ex:
            LOG.append(f"registry selftest unavailable: {str(_ex)[:60]}")
    except Exception:
        pass
    if GUARD["ok"] is not None:
        body += [f"Live guards: {'OK' if GUARD['ok'] else 'REFUSED'}" + (f" - {GUARD['why']}" if GUARD["why"] else "")
                 + " (the daily stop counts only the bot's own orders).", ""]
    try:   # spec #4 stacking cap, REPORT ONLY (Nov 2): counts only, nothing is changed
        _sc = [x for x in (stack_cap_report(r) for r in results) if x]
        body += [f"Stack cap (report-only): {sum(1 for x in _sc if x['would_cap'])} would-cap of {len(_sc)} live order set(s)"
                 + "".join(f" | {x['order_units']}u" for x in _sc if x["would_cap"]), ""]
    except Exception:
        pass
    _lrows = [ledger_row(r, now) for r in results]
    try:   # Nov 12: keep the ledger under the email body limit by shrinking ONLY the shadow fields (never the registry fields)
        _lrows, _lstage = lvsh.cap_rows(_lrows)
        if _lstage:
            print(f"line-value capture capped at stage {_lstage} to fit the ledger email.")   # counts only
    except Exception:
        pass
    body += ["LEDGER (machine-readable, one row per play; latency = decision time minus first alert time)",
             json.dumps(_lrows, separators=(",", ":"))]
    first = ", ".join(short(r) for r in places[:3]) + ("..." if len(places) > 3 else "")
    # Nov 12 (Peter): DISPATCHED must not be reported as PLACED before the venue confirms. A Novig
    # order is recorded status "placed" the moment the home runner ACCEPTS the dispatch, with
    # venue_order_id None and fills_read False - the venue id only arrives later, from a runner
    # result row. Counting that as "placed" in the subject overstated what the venue had done.
    #
    # The STATUS STRING IS DELIBERATELY UNCHANGED. bot_orders(), the daily stop, the lane limits and
    # the duplicate blocking all key on status == "placed", and a dispatched order's money IS at
    # risk, so recording it any other way would under-count exposure - fail-OPEN on the one guard
    # that caps a losing day. This is a REPORTING split only: the same rows, counted separately.
    _is_placed = lambda r: (r["live"].get("order") or {}).get("status") == "placed"
    _awaiting = lambda r: ((o_ := (r["live"].get("order") or {})).get("sent_to_runner")
                           and not o_.get("venue_order_id"))
    ndispatched = sum(1 for r in golive if _is_placed(r) and _awaiting(r))
    nplaced = sum(1 for r in golive if _is_placed(r) and not _awaiting(r))
    send((f"Bets LIVE: {nplaced} placed" + (f", {ndispatched} dispatched (awaiting Novig confirmation)"
                                            if ndispatched else "") + ", " if px_live.LIVE else "Bets dry run: ") + f"{len(golive)} would go live, {nw} would bet" + (f" ({first})" if places else "") + (f", {len(helds)} held" if helds else "")
         + f", {len(skips)} skipped",
         "\n".join(body))
    print(f"Dry-run email sent: {len(golive)} would go live, {nw} would place, {len(helds)} held, {len(skips)} skipped.")   # counts only
    _phase("report email built + sent")
    try:   # Dec 10 (Peter: "Do not allow an active lane to remain silently unverified"): the lane-health monitor's heartbeat
        monitor_heartbeat_check()
    except Exception as _hx:
        print(f"lane-health heartbeat check skipped: {type(_hx).__name__}")
    # Nov 12: which rule set the line-conversion prices in THIS run, printed once so activation is verifiable from the log
    print(f"line-value mode: {lv_mode()} ({'REPLACEMENT maximum' if lv_mode() == 'live' else 'legacy half-point credit'}) "
          f"for selection, order limit and recheck; capture {'on' if os.environ.get('LINE_VALUE_SHADOW', '1') != '0' else 'off'}; "
          f"Pinnacle reference read {'on' if os.environ.get('LINE_VALUE_PIN_READ') == '1' else 'off'} (optional).")
    if _PIN_USAGE:   # Nov 12: bounded Pinnacle diagnostic - report actual credit usage (counts only)
        print(f"Pinnacle reads this run: {_PIN_USAGE.get('calls_this_run', 0)}; The Odds API used {_PIN_USAGE.get('x-requests-used')}, "
              f"remaining {_PIN_USAGE.get('x-requests-remaining')}, last call cost {_PIN_USAGE.get('x-requests-last')}.")
    rested = sum(1 for r in results if ((r.get("live") or {}).get("rest") or {}).get("status") == "placed")
    if nplaced or rested:   # Oct 29 (Muse): a private balances email right after any live order or resting bid
        try:
            import balances
            os.environ["BAL_REASON"] = "after a live order"
            balances.main()
        except Exception as ex:
            print(f"balances email failed: {str(ex)[:60]}")


if __name__ == "__main__":
    try:
        main()
    finally:
        after_run()   # Dec 7 (Peter): never raises, never changes the exit code
