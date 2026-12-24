#!/usr/bin/env python3
"""EXECUTED CLV - Lane 1 filled bets, priced at what the books actually filled (Peter, item 2:
"Books fill").

WHAT WAS MISSING. clv_report.py says it plainly: "Actual Executed CLV UNAVAILABLE - no executed-fill
record is wired to this population. Needs the venues' own fill histories; not inferred from a
displayed price." This wires them.

WHY THE ALERT EMAILS CANNOT ANSWER IT. A "Bets LIVE" email is written when the order is SENT, so a
resting bid that fills a minute later is recorded as "[PLACED: $0.00 filled, asked $91.80]" with
filled_stake null. 24 such emails carry a non-zero placed amount against 26 placed events. Counting
fills from the alert stream therefore cannot be right at any sample size - it is not a coverage
problem that more days would fix. The books' own records are the only authoritative fill prices, and
the tracker already holds them.

HOW THE JOIN WORKS - all of it already existed, none of it is new here:
  * the books' own fill records   tracker_build.read_novig / read_prophetx / read_kalshi / read_pmus
  * the Lane 1 link              tracker_build.bot_keys() lifts the bot's play keys out of its own
                                 "Bets LIVE" emails; bot_match() ties a book's fill row to them, and
                                 the result is stored on the row as source == "bot"
  * the verified Pinnacle close  clv_ledger.find_fixture / close_for, same path clv_report uses
  * the fee                      clv_std, fee model below
This script adds exactly one thing: the CLV of the price the book really filled.

THE FEE BASIS, WHICH IS THE ONE DECISION THAT CAN MAKE EVERY NUMBER WRONG. The tracker does not
store a quoted price; it stores the MONEY. Novig and Polymarket US rows carry
price = p_to_american(cost / payout) - real dollars in over real dollars out - so any fee charged at
the trade is ALREADY inside that price and applying a fee again would double-count it. ProphetX rows
carry the book's own displayed American price (read_prophetx: pr = int(t["price"])), which is a quote
and carries no fee at all, and ProphetX bills 2% of net gains per market at SETTLEMENT, so for
ProphetX the fee must be applied. That split is a property of how each reader builds its row, not an
assumption about the venues:

  Novig        cost/payout, fee-inclusive by construction, and Novig's pre-game fee is 0 anyway
               -> raw == net. UNAMBIGUOUS.
  ProphetX     the book's displayed price, no fee in it; 2% of net gains applies at settlement
               -> fee applied here. UNAMBIGUOUS.
  Kalshi       cost/contracts. Whether Kalshi's API "cost" is gross or net of its trading fee is NOT
  Polymarket   established in this repo, so these are reported as a BRACKET - as filled, and with
  US           the taker fee applied - and never folded into the headline. Naming the uncertainty is
               the point; picking the rounder number is how the Polymarket fee got set wrong on
               25 Oct.

CATEGORY DISCIPLINE (CLV_STANDARD.md section 2). This produces Executed CLV and nothing else. It is
never averaged with AUTO Opportunity, MANUAL Opportunity, Passive Posting or Paper Fill-Supported
CLV, and an unfilled order never appears here at all.

COST: zero OddsPapi credits by default. CACHE_ONLY skips any fixture whose Pinnacle history is not
already on disk, because hist_cache.get_hist() FETCHES whatever it is asked for and cannot find.
Set XC_CACHE_ONLY=0 to allow purchases - it will say what it bought.

Read-only: places no bet, changes no rule, opens no file for writing. Dollars go to the private
email; the Actions log gets counts only.
"""
import tracker_store  # noqa: E402  (Dec 8: every tracker read takes the newest copy)
import json
import math
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import clv_std as cs
import executor as ex
import live_ledger as ll
import hist_cache as hc
import toa
import tracker_build as tb

ET = tb.ET
TSTATE = "tracker/state.enc"
ACCT, LEDGER_LANE = None, {}
REPORT_LANE = {}   # Dec 17: lane labels for reporting (12K by version and sport)
PLAY_OF = {}       # Dec 17: tracker row id -> (ledger play key, bot decision time)
DAYS = int(os.environ.get("XC_DAYS", "") or "30")
UNIT = float(os.environ.get("EXEC_UNIT", "") or "200")
CACHE_ONLY = (os.environ.get("XC_CACHE_ONLY", "") or "1") != "0"
# Dec 16 (Peter: recover certified CLV): /historical-odds is a FREE path (credit_gate.FREE_PATHS), so with XC_HIST_FREE=1 a
# missing Pinnacle history is downloaded instead of excluded. The market map is still read off disk (load_markets bills).
HIST_FREE = (os.environ.get("XC_HIST_FREE") or "0") == "1"
TOL = 1e-9

# How each venue's stored price relates to a NET price. See the docstring: this follows from how
# tracker_build builds the row, not from a guess about the venue.
#   "money"  the price is already real-dollars-in / real-dollars-out, so it IS the net price
#   "quote"  the price is a displayed quote, so the venue's fee still has to come off
# Dec 16: ProphetX rows are netted on ProphetX's ACTUAL fee schedule (px_actual_net), not the 2%-of-gains model.
# Dec 17 (Peter: resolve the Kalshi fees): tracker_build prices a Kalshi row from market_exposure / contracts, and the
# settled row takes fee_cost off SEPARATELY (profit = revenue - cost - fee) - so the stored price EXCLUDES Kalshi's fee.
# Kalshi is a "quote" venue: its fee comes off here (taker schedule - conservative for a resting fill).
BASIS = {"novig.us": "money", "polymarket.us": "money", "kalshi": "quote",
         "prophetx": "quote", "hardrockbet": "money"}
# Venues where that reading is not established, so they are bracketed and kept out of the headline.
AMBIG = ("polymarket.us",)
L = []


MONEY = re.compile(r"\$\s*[+-]?[\d,]+(?:\.\d+)?")

# CLV-WORKS per-row export (Muse's runner is built and idle waiting on this). One row per GRADED
# BOT FILL, including the excluded ones with their reason, so the population is auditable rather
# than taken on trust - the same principle sent_export.py uses.
#
# NO STAKES, NO DOLLARS, NO BALANCES, NO ACCOUNT DATA, NO KEYS. Peter's export rule, and it is why
# stake/profit are deliberately absent from these columns even though the rows carry them: an
# export leaves here and the figures that matter for grading are prices and closes, not size.
XCOLS = ["day", "placed", "fill_type", "tracker_source", "lane", "order_id", "close_source", "league", "game", "bet", "venue",
         "fee_basis", "in_headline", "fill_american", "fill_raw_decimal", "fill_net_decimal", "venue_fee_decimal",
         "pin_close_line", "pin_close_novig_prob", "pin_fair_american", "muse_tracker_match",
         "executed_clv_pct", "executed_clv_pct_alt_basis", "beat_close", "result",
         "included", "exclusion_reason", "fee_model",
         # Dec 17 (Muse: 198 of 282 certified bets matched her tracker): a reliable join key and the trigger
         "tracker_row_id", "muse_tracker_key", "play_key", "trigger_utc"]


def send_csv(subject, body, rows, filename):
    """The per-row export, as a CSV attachment on the private email - the same channel
    sent_export.py uses. A local copy of the sender because COLS there is module-level; there is
    no shared model here to drift, unlike a fee schedule."""
    import csv
    import io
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
    user, pw, to = ex.gmail()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=XCOLS, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    m = MIMEMultipart()
    m["Subject"], m["From"], m["To"] = subject, user, to
    m.attach(MIMEText(body, "plain", "utf-8"))
    part = MIMEBase("text", "csv")
    part.set_payload(buf.getvalue().encode("utf-8"))
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", "attachment", filename=filename)
    m.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as sv:
        sv.login(user, pw)
        sv.sendmail(user, [to], m.as_string())


def say(t=""):
    """Email body AND the public log. Only for lines that carry no money.

    The money check is not decoration: it is the guard that makes the rule hold even if someone
    later edits a line here without remembering that this repo is public. A dollar amount routes
    itself to the email instead of the log rather than relying on whoever is editing to notice."""
    L.append(t)
    if MONEY.search(str(t)):
        print("  [line withheld from the public log: carries a dollar amount]")
        return
    print(t)


def priv(t=""):
    """Email body ONLY - never the Actions log.

    Nov 9: run 42564956308 put 28 dollar figures into a PUBLIC Actions log, including the
    staked/P&L total, because say() printed everything and the report carries money. The repo is
    public and the rule is that the log gets counts only. Every line with a dollar amount, a stake,
    a P&L or an ROI goes through priv(); say() is for counts, percentages and field names."""
    L.append(t)


def num(x):
    try:
        return float(x)
    except Exception:
        return None


def wilson(k, n):
    """95% interval on a beat-close rate. Guard 2 asks for the interval, not just the point."""
    if not n:
        return None, None
    p, z = k / n, 1.959964
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return 100 * (c - h), 100 * (c + h)


# Nov 11 (Peter, "go to GitHub, it has all my plays"): the same machinery, pointed at HIS bets as
# well as the bot's. Defaults are unchanged - bot only, graded only - so the existing Executed CLV
# report is byte-identical unless one of these is set. The fee basis is the whole reason to extend
# this file rather than write a new one: net_of() already knows which venues store money (fee
# inside) and which store a quote (fee still to apply), and getting that wrong is how the
# Polymarket fee came to be set wrong on 25 Oct.
SOURCES = tuple(x.strip().lower() for x in (os.environ.get("XC_SOURCES") or "bot").split(",") if x.strip())
UNGRADED = (os.environ.get("XC_UNGRADED") or "") == "1"
# Nov 27 (Peter): default window = the live ledger's start, so this report and last50 cover the same plays.
SINCE_ET = (os.environ.get("XC_SINCE") or "2026-11-12").strip()      # YYYY-MM-DD, ET day, inclusive


PX_FEE_FROM = "2026-12-10"   # first ProphetX trade carrying a fee (ProphetX settled record, Dec 16)
PX_FEE_COEF = 0.025          # fee = coef x contracts x p x (1-p): 0.0251 / 0.0250 / 0.0249 on the three charged trades


def px_actual_net(raw_dec, placed_day):
    """Net decimal on ProphetX's ACTUAL schedule. Before PX_FEE_FROM: 2% of net gains, charged as separate wallet "Fees"
    rows (verified Nov 6 from 8 wallet rows; the per-trade fee field is 0 on those 400 trades because the charge is not on
    the trade). From PX_FEE_FROM: the per-trade fee, 0.025 x contracts x p x (1-p), win or lose - and the Dec 7-13 balance
    tie-out shows no separate 2% debit alongside it."""
    if raw_dec is None or raw_dec <= 1:
        return None
    if not placed_day or placed_day < PX_FEE_FROM:
        return 1 + (float(raw_dec) - 1) * 0.98
    p = 1 / float(raw_dec)
    return 1 / (p * (1 + PX_FEE_COEF * (1 - p)))


def _canon(book):
    """cs.canon, but a venue outside the fee registry (FanDuel, a manual-only book) is returned as 'unregistered:<name>'
    instead of crashing the whole report (Dec 16: all-sources run died on FanDuel); its rows are excluded with that reason."""
    try:
        return cs.canon(book)
    except cs.UnknownVenue:
        return f"unregistered:{str(book).strip().lower()}"


def bet_line(bet):
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*(?:\(|$)", str(bet or "").strip())
    return float(m.group(1)) if m else None


def p_to_am(p):
    if not p or p <= 0 or p >= 1:
        return ""
    return round(-100 * p / (1 - p)) if p >= 0.5 else round(100 * (1 - p) / p)


# Dec 17 (Peter "Fix it": only 239 of 495 rows matched Muse). Muse's rows name teams in full ("Boston Celtics -5.5") where
# ours carry venue codes ("BOS -5.5"), her book names differ from venue keys, and one Muse bet is often several of our
# fills (ProphetX splits a bet into many trades). Match on game day +-1, book, >= 2 shared game words, and the SAME bet:
# over/under and total, or the same team and handicap. Many of our fills may match one Muse row.
BOOKMAP = {"novig": "novig.us", "hard rock": "hardrockbet", "prophetx": "prophetx", "fanduel": "fanduel",
           "kalshi": "kalshi", "polymarket us": "polymarket.us"}
def mbook(b):
    b = str(b or "").lower()
    return {BOOKMAP[k] for k in BOOKMAP if k in b}
def obook(v):
    v = str(v or "").lower().replace("unregistered:", "")
    return v
def toks(s): return {w for w in re.findall(r"[a-z]+", str(s or "").lower()) if len(w) > 2}
def nums(s): return [float(x) for x in re.findall(r"[+-]?\d+(?:\.\d+)?", re.sub(r"\([^)]*\)", "", str(s or "")))]
def kind(s):
    s = str(s or "").lower()
    if "over" in s: return "over"
    if "under" in s: return "under"
    if " ml" in s or s.endswith("ml") or "moneyline" in s: return "ml"
    return "side"
def line_of(s):
    n = nums(s)
    k = kind(s)
    if k in ("over", "under"):
        return abs(n[0]) if n else None
    if k == "ml": return None
    return n[0] if n else None
def team_hit(bet, game, other_bet):
    """our side bet 'BOS -5.5' vs Muse 'Boston Celtics -5.5': same team if the abbreviation/prefix fits the named team."""
    a = re.sub(r"[^a-z ]", "", str(bet).lower()).split()
    b = toks(other_bet)
    if not a: return False
    ab = a[0]
    words = [w for w in re.findall(r"[a-z]+", str(other_bet).lower())]
    init = "".join(w[0] for w in words)
    if bool(b & toks(bet)) or any(w.startswith(ab[:3]) for w in words) or init.startswith(ab[:2]) or (len(ab) <= 4 and ab in init):
        return True
    # Dec 17: venue codes that are not prefixes - NSH/Nashville, FLA/Florida, WSH/Washington, STL/St. Louis. The code's
    # letters appear in order in the team's name, starting with its first letter.
    name = "".join(w for w in words if w not in ("ml", "moneyline"))
    it = iter(name)
    return len(ab) >= 2 and bool(name) and name[0] == ab[0] and all(ch in it for ch in ab)
KALSHI_SPREAD = re.compile(r"^\s*(NOT\s+)?(.+?)\s+wins by over\s+([\d.]+)", re.I)
KALSHI_NOT_TOTAL = re.compile(r"^\s*NOT\s+(over|under)\s+([\d.]+)", re.I)
def same_bet(our_bet, mu_bet, game):
    # Dec 17: Kalshi phrases bets as contracts. "X wins by over L" is X -L; "NOT X wins by over L" is the other team +L;
    # "NOT Over T" is Under T. Muse writes them the ordinary way.
    k = KALSHI_NOT_TOTAL.match(str(our_bet or ""))
    if k:
        our_bet = ("under " if k.group(1).lower() == "over" else "over ") + k.group(2)
    k = KALSHI_SPREAD.match(str(our_bet or ""))
    if k:
        team, ln = k.group(2), float(k.group(3))
        if not k.group(1):
            our_bet = f"{team} -{ln}"
        else:
            lm = line_of(mu_bet)
            return kind(mu_bet) == "side" and lm is not None and abs(lm - ln) < 1e-9 and not team_hit(team, game, mu_bet)
    ko, km = kind(our_bet), kind(mu_bet)
    if {ko, km} <= {"over", "under"}:
        return ko == km and line_of(our_bet) == line_of(mu_bet)
    if ko != km and not ({ko, km} <= {"side", "ml"}):
        return False
    lo, lm = line_of(our_bet), line_of(mu_bet)
    if ko == "side" and km == "side" and lo is not None and lm is not None and abs(lo - lm) > 1e-9:
        return False
    # Dec 17: on one game, a spread at the same signed, non-zero line is the same team (the other side is the opposite
    # sign) - this catches codes with no letters in common with the name (UNM/New Mexico, UMES/Maryland-Eastern Shore).
    if ko == "side" and km == "side" and lo is not None and lm is not None and lo != 0 and abs(lo - lm) < 1e-9:
        return True
    return team_hit(our_bet, game, mu_bet)
def day(s):
    try: return datetime.fromisoformat(str(s)[:10])
    except ValueError: return None
def _match(ours, muse):
    """Dec 17: one Muse row per bet. Fills of the same order go to the same row; otherwise an unused row is preferred,
    so a manual bet and a bot bet on the same game land on their own rows instead of both on the first."""
    out = {}
    used, by_order = set(), {}
    for i, r in enumerate(ours):
        oid = r.get("order_id")
        if oid and oid in by_order:
            out[i] = by_order[oid]
            continue
        d = day(r.get("day")) or day(r.get("placed"))
        hits = []
        for j, m in enumerate(muse):
            # Dec 17: +-7 days, closest first. Muse dates the GAME; our rows carry the day the bet was placed or logged -
            # Street Value NFL is bet up to a week ahead and Hard Rock notes were logged days late, which left whole
            # batches unmatched at +-1. Same book, same game words and the same bet are still required.
            md = day(m.get("event_et")) or day(m.get("placed"))
            if d is None or md is None or abs((d - md).days) > 7: continue
            mb = mbook(m.get("book"))
            if mb and obook(r.get("venue") or r.get("book")) not in mb: continue
            if len(toks(m.get("game")) & toks(r.get("game"))) < 2: continue
            if not same_bet(r.get("bet"), m.get("bet"), r.get("game")): continue
            hits.append(j)
        hits.sort(key=lambda j: abs((d - (day(muse[j].get("event_et")) or day(muse[j].get("placed")))).days))
        free = [j for j in hits if j not in used]
        hit = (free or hits or [None])[0]
        if hit is not None:
            used.add(hit)
            if oid:
                by_order[oid] = hit
        out[i] = hit
    return out


def muse_match(R, excl):
    try:
        import registry
        d, why = registry.read_json("holds/tracker_all_settled.json")
    except Exception as e:
        d, why = None, type(e).__name__
    if not isinstance(d, dict):
        return [f"Muse tracker copy unreadable ({why}) - no record flagged either way"]
    rows = list(R) + list(excl)
    first = min((str(r.get("day") or r.get("placed") or "")[:10] for r in rows if (r.get("day") or r.get("placed"))), default=SINCE_ET)
    mrows = [m for m in (d.get("rows") or []) if str(m.get("placed") or "")[:10] >= SINCE_ET]
    ours = [{"day": r.get("day"), "placed": r.get("placed"), "venue": r.get("book") or r.get("venue"),
             "game": r.get("game"), "bet": r.get("bet"), "order_id": r.get("order_id") or r.get("oid")} for r in rows]
    res = _match(ours, mrows)
    for i, r in enumerate(rows):
        j = res.get(i)
        r["muse_key"] = ("|".join(str(mrows[j].get(k) or "") for k in ("placed", "book", "game", "bet"))
                         if j is not None else "")
        r["muse"] = r["muse_tracker_match"] = (f"matched ({mrows[j].get('source') or ''})" if j is not None
                                               else "MISSING FROM MUSE TRACKER")
    # Dec 18 (CLAUDE.md: do not collapse two states with opposite remedies): a row Muse HAS but has not settled is not
    # missing - Wizards @ Celtics Under 216.5 (Dec 16 BM1 bot fill) sat in her export with a blank status and was
    # reported here as MISSING. Unmatched rows are checked against her OPEN rows (PENDING or blank status) as well.
    try:
        import registry
        od, _w = registry.read_json("holds/tracker_pending.json")
        orows = [m for m in ((od or {}).get("rows") or []) if str(m.get("placed") or "")[:10] >= SINCE_ET]
    except Exception:
        orows = []
    um = [i for i, r in enumerate(rows) if r["muse"] == "MISSING FROM MUSE TRACKER"]
    if orows and um:
        res2 = _match([ours[i] for i in um], orows)
        for k, i in enumerate(um):
            j = res2.get(k)
            if j is not None:
                m = orows[j]
                rows[i]["muse_key"] = "|".join(str(m.get(x) or "") for x in ("placed", "book", "game", "bet"))
                rows[i]["muse"] = rows[i]["muse_tracker_match"] = (
                    f"IN MUSE TRACKER - NOT SETTLED (status {m.get('status') or 'PENDING'})")
    used = {j for j in res.values() if j is not None}
    mu = [m for j, m in enumerate(mrows) if j not in used]
    before = [m for m in mu if str(m.get("event_et") or m.get("placed") or "")[:10] < first]
    later = [m for m in mu if m not in before]
    miss = sum(1 for r in rows if r["muse"] == "MISSING FROM MUSE TRACKER")
    unset = [r for r in rows if str(r["muse"]).startswith("IN MUSE TRACKER - NOT SETTLED")]
    out = [f"{len(rows) - miss - len(unset)} of {len(rows)} of our rows matched a settled Muse row ({len(used)} of {len(mrows)} Muse rows); "
           f"{miss} of ours missing from Muse; {len(unset)} in Muse's tracker but NOT SETTLED there; "
           f"{len(later)} Muse rows with no fill record of ours "
           f"(+{len(before)} placed before our fill records begin {first})"]
    for m in later[:80]:
        out.append(f"    MUSE ONLY: {m.get('event_et') or m.get('placed')} | {m.get('book')} | {m.get('source')} | {m.get('game')} | {m.get('bet')}")
    for r in unset[:80]:
        out.append(f"    MUSE NOT SETTLED: {r.get('day')} | {r.get('book') or r.get('venue')} | {r.get('game')} | {r.get('bet')}")
    for r in [r for r in rows if r.get("muse") == "MISSING FROM MUSE TRACKER"][:80]:
        out.append(f"    OURS ONLY: {r.get('day')} | {r.get('book') or r.get('venue')} | {r.get('game')} | {r.get('bet')}")
    return out


def fill_type(b):
    """AUTOMATED = the bot's fill (tracker source 'bot', or an order the bot's ledger proves); everything else MANUAL."""
    return "AUTOMATED" if (str(b.get("source") or "").lower() == "bot" or b.get("_id") in LEDGER_LANE) else "MANUAL"


def fill_rows():
    """Bot fills by default. With XC_SOURCES / XC_UNGRADED / XC_SINCE, any source and any grade."""
    st = tracker_store.load()
    raw = (st or {}).get("bets")
    rows = ([dict(b, _id=i) for i, b in raw.items()] if isinstance(raw, dict)
            else (raw if isinstance(raw, list) else []))
    out = []
    for b in rows:
        src = str(b.get("source") or "").lower()
        # Nov 27: a fill the ledger proves is the bot's (order-id join) is a bot fill whatever the tracker's source tag
        # says - 24 ProphetX bot fills on the shared account were tagged "Peter" and silently left out.
        if "all" not in SOURCES and src not in SOURCES and b.get("_id") not in LEDGER_LANE:
            continue
        if not UNGRADED and b.get("result") not in ("W", "L", "P"):
            continue
        if num(b.get("price")) is None:
            continue
        if SINCE_ET:
            # Nov 27 (Peter): strategy reporting uses the PLACEMENT date everywhere
            d = str(b.get("placed") or b.get("first_seen") or b.get("date") or "")[:10]
            if d and d < SINCE_ET:
                continue
        out.append(b)
    return out, len(rows)


def why_no_fixture(st, q, lg):
    """Which GATE did this fill fail? Measured per gate, so the fix is aimed rather than guessed.

    find_fixture returns a bare None whether the league was wrong, the clock was wrong, the names
    did not overlap, or two fixtures tied. Those need different fixes, and "no fixture matched" at
    24% of the population is too big a hole to attack blind."""
    # Nov 12: union, to stay identical to clv_ledger.find_fixture. This function exists to explain
    # that matcher's refusals, so if it built `words` differently it would report a gate the real
    # matcher never hit - a diagnostic that lies is worse than none.
    words = (tb.toks(" ".join(t.get("name", "") for t in q.get("teams") or []))
             | tb.toks(q.get("game"))) - tb.WEAK
    gs = cl.tp(q.get("game_start"))
    fx = (st.get("fixtures") or {})
    if not words:
        return ("no usable team words", q.get("game"), "")
    same_lg = [f for f in fx.values() if f.get("lg") == lg]
    if not same_lg:
        return (f"no fixture at all in league {lg!r}", q.get("game"), "")
    in_win = [f for f in same_lg
              if not (gs and cl.tp(f.get("start"))
                      and abs((cl.tp(f.get("start")) - gs).total_seconds()) > 36 * 3600)]
    if not in_win:
        return (f"league {lg} has fixtures but none within 36h", q.get("game"), "")
    qual = [f for f in in_win if cl._qualifies(f, lg, gs, words)]
    if len(qual) > 1:
        # whether a start time was present decides what fixes this: with one, the window already
        # applied and the fixture cache really does hold two candidates (likely duplicates); with
        # none, the window was skipped and the fallback date is the fix.
        tag = ("AMBIGUOUS even WITH a start time - duplicate fixtures in the cache"
               if q.get("_start_was_given") else
               "AMBIGUOUS because no start time was on the row - window skipped")
        return (tag, q.get("game"),
                " | ".join(f"{f.get('p1')} v {f.get('p2')} @ {f.get('start')}" for f in qual[:3]))
    # none qualified: show the closest near-miss and what the token test actually saw
    best, bs = None, -1
    for f in in_win:
        a = (tb.toks(f.get("p1") or "") - tb.WEAK) & words
        c = (tb.toks(f.get("p2") or "") - tb.WEAK) & words
        s = len(a) + len(c)
        if s > bs:
            best, bs = (f, a, c), s
    if not best or bs <= 0:
        return ("no token overlap with any fixture in the window", q.get("game"), "")
    f, a, c = best
    gate = ("one side matched nothing" if not (a and c) else
            "a side was carried only by words the other side also matched" if not ((a - c) and (c - a)) else
            "neither side reached the two-distinctive-token floor")
    return (gate, q.get("game"),
            f"closest: {f.get('p1')} v {f.get('p2')}  p1 hit {sorted(a)}  p2 hit {sorted(c)}")


def net_of(book, raw_dec, league, live):
    """The NET decimal for a stored fill price, by that venue's basis."""
    if BASIS.get(book) == "money":
        return raw_dec                      # the fee is already in the money
    return cs.net_dec(book, raw_dec, maker=False, league=league, live=live)


TOA_N = [0]
# one name per lane for the by-lane table (the tracker carries several spellings; stored data untouched)
LANE_NAME = {"rules": "Lane 1", "phase 1": "Lane 1", "lane 1": "Lane 1", "r1": "R1", "board v3": "Board V3",
             "board v4": "Board V4", "dogs": "Dogs", "ncs": "NCS",
             # Nov 28: both spellings. This map is looked up by DISPLAY name lowercased
             # ("12k"), while the lane's own key is "12k" - carrying one and not the
             # other is how a lane's fills land in the report as Unattributed.
             "12k": "12K", "misprice": "MISPRICE", "bm1": "BM1"}   # Nov 28: was two entries ("all3" and the lowercased display "all-3");
             # the rename collapsed them into one duplicate key. Harmless - both lookups are now
             # the same string - but a duplicate key is a trap, so it is one entry deliberately.


def main():
    now = datetime.now(timezone.utc)
    say("EXECUTED CLV - Lane 1 fills at the price the books actually filled")
    say(cs.stamp())
    say(f"fee model {cs.FEE_MODEL} | window {DAYS}d | "
        f"{'CACHE ONLY - zero OddsPapi credits' if CACHE_ONLY else 'PURCHASES ALLOWED'}")
    say()

    global ACCT, LEDGER_LANE
    try:
        _src = ll.load()
        ACCT = ll.account(*_src, ll.feed_alerts()) if _src else None
    except Exception as _e:
        say(f"  ledger attribution unavailable ({type(_e).__name__}) - every fill is UNATTRIBUTED")
        ACCT = None
    LEDGER_LANE = ll.lane_of_rows(ACCT) if ACCT else {}
    global REPORT_LANE
    REPORT_LANE = ll.report_lane_of_rows(ACCT) if ACCT else {}   # Dec 17: 12K by version and sport in every table
    global PLAY_OF
    PLAY_OF = {i: (p.get("key") or "", p.get("t") or "") for p in ((ACCT or {}).get("plays") or []) for i in (p.get("rows") or [])}

    # Nov 27 (Peter: "Resolve the failed executed_clv consistency check"). The authoritative per-strategy table
    # is printed from ONE source (live_ledger.lane_summary) so this report, last50_report and reconcile_live are
    # identical by construction - and reconcile_live verifies that. But main() has early returns above the
    # printing site (no graded bot fill; nothing verified), and on those paths the table never printed at all,
    # so the identity check read 0 lines and reported DIFFERENT every run. The table does not depend on this
    # report's own fill join, so it is emitted on EVERY path now, once, through this helper.
    def lane_table():
        if lane_table.done:
            return
        lane_table.done = True
        say()
        for _ln in (ll.lane_summary(ACCT) if ACCT else ["  AUTHORITATIVE LIVE TABLE unavailable: ledger not readable"]):
            say("  " + _ln if not _ln.startswith("  ") else _ln)
    lane_table.done = False

    try:
        F, total = fill_rows()
    except Exception as e:
        say(f"tracker state unreadable ({type(e).__name__}: {str(e)[:80]})")
        say("Nothing computed. This job needs tracker/state.enc, which only decrypts inside Actions.")
        lane_table()
        try:
            ex.send("Bets EXECUTED CLV (state unreadable)", "\n".join(L))
        except Exception:
            pass
        return 1

    say("=" * 74)
    say("POPULATION - what the books' own records give us")
    say("=" * 74)
    say(f"  tracker rows                       {total}")
    say(f"  bot fills (tagged bot, or proven by a ledger order) AND graded {len(F)}")
    if not F:
        say()
        say("  No graded bot fill is in the tracker state. That is the finding, not an error:")
        say("  Executed CLV cannot be computed without a filled price, and the join that tags a")
        say("  fill as the bot's is tracker_build.bot_keys/bot_match over the 'Bets LIVE' emails.")
        say("  If fills exist but none is tagged, that join is what to look at - not this script.")
        lane_table()
        try:
            ex.send("Bets EXECUTED CLV (no graded bot fills)", "\n".join(L))
        except Exception:
            pass
        print(f"executed clv: rows {total}, graded bot fills 0")
        return 0

    bybook = Counter(_canon(b.get("book")) if b.get("book") else "(none)" for b in F)
    say()
    say("  by venue, with the basis its stored price is on:")
    for bk, n in bybook.most_common():
        bs = BASIS.get(bk, "?")
        note = ("  net by construction" if bs == "money" and bk not in AMBIG else
                "  fee applied here" if bs == "quote" else
                "  BRACKETED - basis not established" if bk in AMBIG else "  unknown basis")
        say(f"    {bk:16s} {n:4d}   price is {bs:6s}{note}")

    # ---------------------------------------------------------------- the closes
    st = {"fixtures": {}, "fx_last": {}}
    try:
        prev = cl.tb.dec(json.load(open(cl.STATE)))
        st["fixtures"] = dict(prev.get("fixtures") or {})
        st["fx_last"] = dict(prev.get("fx_last") or {})
        say(f"\n  fixture cache: reusing {len(st['fixtures'])} fixtures - nothing re-purchased")
    except Exception as e:
        say(f"\n  fixture cache unavailable ({type(e).__name__}) - fixtures would be fetched")

    # clv_ledger.load_markets() BILLS when clv/markets.json is older than 7 days: it falls through
    # to api("/markets", True) + bill(). "Zero credits" cannot rest on that file happening to be
    # fresh today, so in CACHE_ONLY we read the file ourselves and never reach the paid call. A
    # stale or missing map costs us market ids, which shows up as an honest exclusion below - it
    # never produces a wrong number. That silent fall-through is how plimit-level spent 5
    # unapproved credits on 6 Nov.
    if CACHE_ONLY:
        try:
            _mk = json.load(open(cl.MKFILE))
            mkmap = _mk.get("m") or {}
            _age = (now - cl.tp(_mk["fetched"])).days
            say(f"  market map: {len(mkmap)} entries, {_age}d old, read from disk - no paid call"
                + ("  (STALE: load_markets would have bought a refresh)" if _age >= 7 else ""))
        except Exception as e:
            mkmap = {}
            say(f"  market map unavailable ({type(e).__name__}) - proceeding without it; closes that")
            say("    need a market id will be excluded rather than bought")
    else:
        mkmap = cl.load_markets(st, now)

    miss = Counter()
    unmatched = []
    excl = []
    R = []
    for b in F:
        lg = b.get("league")
        # Nov 9: "teams" was missing from this dict, and find_fixture PREFERS it over "game" -
        # words = toks(teams names) or toks(game). tracker_build.read_status stores ESPN's full
        # team names there whenever the bet matched a game, which is exactly the canonical naming
        # the matcher wants, while b["game"] is the BOOK's own terse string. Omitting it made every
        # fill match on the weaker source. "no fixture matched" was 10 of 41 fills, 24% of the
        # population, and this was my caller's fault, not the matcher's.
        # Nov 9, second finding: 8 of the 10 unmatched fills failed as AMBIGUOUS, not on names.
        # _qualifies only applies its 36h window when a start time is present -
        #     if gs and fs and abs(fs - gs) > 36h: return False
        # - so a fill with NO game_start skips the window, every meeting of those two teams all
        # season qualifies, and find_fixture rightly returns None rather than pick one. Two teams
        # playing twice is enough to do it. So supply a date when game_start is absent: a graded
        # fill's settle time is within 36h of its own game for any normal market. This can only
        # help or stay neutral - a fallback more than 36h out excludes the right fixture and the
        # fill stays unmatched, which is the safe outcome, never a confidently wrong one.
        gstart = (b.get("game_start") or b.get("settled") or b.get("placed")
                  or b.get("first_seen"))
        q = {"bet": b.get("bet"), "league": lg, "game": b.get("game"), "teams": b.get("teams"),
             "game_start": gstart, "book": b.get("book"),
             "_start_was_given": bool(b.get("game_start"))}
        def drop(reason):
            # one place for both, so the Guard 2 counts and the exported rows can never disagree
            miss[reason] += 1
            excl.append({"day": str(b.get("game_start") or "")[:10], "placed": str(b.get("placed") or "")[:10],
                         "order_id": str(b.get("order_ref") or b.get("order_id") or ""), "book": b.get("book"),
                         "tracker_row_id": b.get("_id") or "", "play_key": PLAY_OF.get(b.get("_id"), ("", ""))[0],
                         "trigger_utc": PLAY_OF.get(b.get("_id"), ("", ""))[1],
                         "fill_type": fill_type(b), "tracker_source": b.get("source") or "",
                         "lane": REPORT_LANE.get(b.get("_id")) or "UNATTRIBUTED", "league": lg,
                         "game": b.get("game"), "bet": b.get("bet"),
                         "venue": _canon(b.get("book")) if b.get("book") else "",
                         "fee_basis": BASIS.get(_canon(b.get("book")) if b.get("book") else "", ""),
                         "fill_american": num(b.get("price")), "result": b.get("result"),
                         "included": 0, "exclusion_reason": reason, "fee_model": cs.FEE_MODEL})
        # Nov 26 (Peter): where OddsPapi has no fixture or no cached history, the SAME exact-line Pinnacle no-vig
        # close is read from The Odds API store (toa.close_for_row, cache-only). The fill's own after-fee price is
        # used below exactly as before; only the close's source differs, and it is counted separately.
        def _toa():
            c2, w2 = toa.close_for_row(q, lg)
            return c2 if c2 and (now - cl.tp(toa.fixtures(lg)[w2]["start"])) >= hc.FINAL_AFTER else None
        c = None
        fid = cl.find_fixture(st, q)
        if not fid:
            c = _toa()
            if not c:
                drop("no fixture matched")
                unmatched.append(why_no_fixture(st, q, lg))
                continue
        if c is None:
            f = st["fixtures"][fid]
            start = cl.tp(f.get("start")) or cl.tp(b.get("game_start"))
            if not start:
                drop("no game start")
                continue
            if now - start < hc.FINAL_AFTER:
                drop("game not final yet")
                continue
            if CACHE_ONLY and not HIST_FREE and not os.path.exists(hc._path(fid, "pinnacle")):
                c = _toa()
                if not c:
                    drop("Pinnacle close not in cache (not bought)")
                    continue
        if c is None:
            h = hc.get_hist(fid, ["pinnacle"], start)
            if isinstance(h, dict) and h.get("_error"):
                c = _toa()
                if not c:
                    drop("history error")
                    continue
        if c is None:
            c, why = cl.close_for(q, f, cl.book_markets(h, "pinnacle"), mkmap, start, lg)
        if c and c.get("src") == toa.SRC:
            TOA_N[0] += 1
            start = cl.tp(c.get("snap_ts")) or now
        if not c:
            drop(f"no verified same-line close ({str(why)[:28]})")
            continue
        # Dec 16 (Peter: "No placeholders or modelled conversions in certified results"). close_for returns a half-point
        # CONVERSION ("main X moved to Y") when Pinnacle did not hang our number at the close; this report took it as a
        # close. Only a verified same-line close (clv_std.close_verified: "own line" / "moneyline") is certified now.
        if not cs.close_verified(c.get("how")):
            drop(f"modelled close, not certified ({str(c.get('how'))[:30]})")
            continue

        bk = _canon(b.get("book"))
        if bk.startswith("unregistered:"):
            drop("venue not in the fee registry (no certified fee basis)")
            continue
        am = num(b.get("price"))
        raw = cl.am_to_dec(am)
        try:
            nd = net_of(bk, raw, lg, False)
            if bk == "prophetx":
                # Dec 16 (Peter): ProphetX's ACTUAL schedule by date - 2% of gains (wallet Fees rows) before Dec 10, the
                # per-trade 0.025 x contracts x p x (1-p) since (px_settled_fees, three trades to the cent).
                nd = px_actual_net(raw, str(b.get("placed") or b.get("first_seen") or "")[:10])
        except cs.UnknownVenue:
            drop("venue not in the registry")
            continue
        R.append({
            "day": start.astimezone(ET).strftime("%Y-%m-%d"),
            "book": bk, "lg": lg, "game": b.get("game"), "bet": b.get("bet"),
            "am": am, "net_dec": nd,
            "clv": 100 * (c["p"] * nd - 1),
            # the other side of the bracket, for the two venues whose basis is not established
            "clv_alt": (100 * (c["p"] * cs.net_dec(bk, raw, league=lg) - 1)
                        if bk in AMBIG else None),
            "pin_p": c["p"],            # the verified close itself, so the export can be re-graded
            "beat": c["p"] * nd > 1 + TOL,
            "stake": num(b.get("stake")), "profit": num(b.get("profit")), "res": b.get("result"),
            # Nov 27 (Peter): the lane comes ONLY from the bot's own order rows (live_ledger), never the tracker's display
            # label; a fill the ledger cannot place is UNATTRIBUTED and counts for no strategy.
            "lane": REPORT_LANE.get(b.get("_id")) or "UNATTRIBUTED", "src": c.get("src") or "oddspapi",
            "_id": b.get("_id"),
            # Dec 16 (Peter): automated vs manual fills kept apart; placement date and tracker source for the Muse match
            "placed": str(b.get("placed") or b.get("first_seen") or "")[:10], "tsrc": b.get("source") or "",
            "fill_type": fill_type(b),
            # Dec 16 (Peter: every nightly export carries these): the venue's order id, the exact close line and fair
            "oid": str(b.get("order_ref") or b.get("order_id") or ""), "raw_dec": raw,
            "line": c.get("our_line") if c.get("our_line") is not None else bet_line(b.get("bet")),
        })

    say()
    say("=" * 74)
    say("GUARD 2 - exclusions, reported with the headline (CLV_STANDARD.md section 3)")
    say("=" * 74)
    say(f"  graded bot fills considered        {len(F)}")
    for k, n in miss.most_common():
        say(f"    excluded, {k:44s} {n:4d}")
    say(f"  verified same-line sample          {len(R)}  (closes from The Odds API store: {TOA_N[0]})")
    # Dec 16 (Peter): certified CLV by fill type and strategy - AUTOMATED and MANUAL never pooled. Headline venues only
    # (the Kalshi / Polymarket US fee bracket stays out, as everywhere in this report). Coverage = certified / considered.
    say()
    say("  CERTIFIED EXECUTED CLV BY FILL TYPE AND STRATEGY (exact-line Pinnacle no-vig close; no modelled closes)")
    _cons = Counter((fill_type(b), REPORT_LANE.get(b.get("_id")) or str(b.get("source") or "?")) for b in F)
    _grp = {}
    for r in R:
        if r["book"] in AMBIG:
            continue
        _grp.setdefault((r["fill_type"], r["lane"] if r["lane"] != "UNATTRIBUTED" else (r["tsrc"] or "?")), []).append(r)
    for (ft_, ln_), rs in sorted(_grp.items(), key=lambda kv: (kv[0][0], -len(kv[1]))):
        cv = [r["clv"] for r in rs]
        say(f"    {ft_:9s} {str(ln_)[:24]:24s} n {len(rs):3d} of {_cons.get((ft_, ln_), 0):3d} considered | "
            f"CLV {sum(cv) / len(cv):+6.2f}% | beat close {sum(r['beat'] for r in rs)}/{len(rs)}")
    if F:
        say(f"  coverage                           {100 * len(R) / len(F):.1f}% of graded bot fills")

    if unmatched:
        # "no fixture matched" is the biggest single hole in this measurement, so it is broken down
        # by GATE rather than left as one number. Each gate needs a different fix.
        say()
        say("  WHY the unmatched fills failed, by gate:")
        for g, n in Counter(g for g, _, _ in unmatched).most_common():
            say(f"    {n:3d}  {g}")
        priv("")
        priv("  the unmatched fills, with the closest fixture and what the token test saw:")
        for g, game, detail in unmatched:
            priv(f"    [{g}] {game}")
            if detail:
                priv(f"        {detail}")
    if not R:
        say()
        say("  No fill cleared the standard's requirements, so there is no Executed CLV to report.")
        say("  The standard forbids a modelled or converted close in a headline figure, so this")
        say("  reports nothing rather than something weaker. The exclusion counts above say why.")
        lane_table()
        try:
            ex.send("Bets EXECUTED CLV (no verified closes)", "\n".join(L))
        except Exception:
            pass
        print(f"executed clv: graded bot fills {len(F)}, verified 0, "
              f"top exclusion {miss.most_common(1)[0][0] if miss else '-'}")
        return 0

    # ---------------------------------------------------------------- the headline
    clean = [r for r in R if r["book"] not in AMBIG]
    say()
    say("=" * 74)
    say("EXECUTED CLV  (CLV_STANDARD.md section 2: this category only, never merged)")
    say("=" * 74)

    def block(rows, title, note=""):
        if not rows:
            say(f"\n  {title}: no rows")
            return
        n = len(rows)
        m = sum(r["clv"] for r in rows) / n
        k = sum(1 for r in rows if r["beat"])
        lo, hi = wilson(k, n)
        say(f"\n  {title}")
        if note:
            say(f"    {note}")
        say(f"    n                    {n}")
        say(f"    Executed CLV         {m:+.2f}%   (mean, net of fees, at the filled price)")
        say(f"    beat the close       {k}/{n} = {100 * k / n:.1f}%   95% CI [{lo:.1f}%, {hi:.1f}%]")
        say(f"    excludes a coin flip {'YES' if (lo > 50 or hi < 50) else 'NO'}")
        st_ = sum(r["stake"] or 0 for r in rows)
        pf = sum(r["profit"] or 0 for r in rows)
        w = sum(1 for r in rows if r["res"] == "W")
        l_ = sum(1 for r in rows if r["res"] == "L")
        p_ = sum(1 for r in rows if r["res"] == "P")
        say(f"    record               {w}-{l_}" + (f"-{p_}" if p_ else ""))
        if st_:
            # money: private email only. The log gets the unit-denominated version, which is
            # what Peter wants in chat anyway and carries no account size.
            priv(f"    staked / P&L         ${st_:,.2f} / ${pf:+,.2f}   ROI {100 * pf / st_:+.1f}%")
            say(f"    P&L in units         {pf / UNIT:+.2f}u on {st_ / UNIT:.2f}u staked"
                f"   ROI {100 * pf / st_:+.1f}%")

    block(clean, "HEADLINE - venues whose fee basis is established (Novig, ProphetX, Hard Rock)",
          "Novig: price is already net. ProphetX: 2% of net gains applied here.")

    # Nov 26 (Peter): actual bot plays by lane - after-fee units, ROI, mean certified CLV, beat-close, first and
    # second half by date. Same rows and same math as the headline; units only in the log.
    # Nov 27 (Peter): per-strategy results are the ONE shared table (live_ledger.lane_summary), identical to last50.
    lane_table()
    say("\n  EXECUTED CLV per fill by authoritative lane (fill legs, headline venues; fills the ledger cannot place are"
        " UNATTRIBUTED)")
    for ln in sorted({r["lane"] for r in clean}):
        part = [r for r in clean if r["lane"] == ln]
        say(f"    {ln[:14]:<14} fills {len(part):>3} | executed CLV {sum(r['clv'] for r in part) / len(part):+.2f}% | "
            f"beat {100 * sum(r['beat'] for r in part) / len(part):.0f}%")

    amb = [r for r in R if r["book"] in AMBIG]
    if amb:
        n = len(amb)
        a1 = sum(r["clv"] for r in amb) / n
        a2 = sum(r["clv_alt"] for r in amb) / n
        say(f"\n  BRACKET - Kalshi and Polymarket US ({n} fill(s)), KEPT OUT of the headline")
        say(f"    taking the stored price as already net : {a1:+.2f}%")
        say(f"    applying the taker fee on top of it    : {a2:+.2f}%")
        say(f"    The truth is one of these two. Which one depends on whether those venues' API")
        say(f"    'cost' is gross or net of the trading fee, which this repo has not established.")
        say(f"    One API response for a known fill settles it; until then it stays a bracket.")

    say()
    say("=" * 74)
    say("GUARD 1 - the scope this figure applies to (CLV_STANDARD.md section 3)")
    say("=" * 74)
    say("  Population      Lane 1 bot fills as the VENUES recorded them, not as the alert stream")
    say("                  reported them. Tagged by tracker_build.bot_keys/bot_match.")
    say("  Execution basis actual filled price, net of fees, taker side.")
    say("  Category        Executed CLV. Not AUTO, not MANUAL, not Passive Posting, not Paper.")
    say(f"  Sample          {len(clean)} in the headline"
        + (f", {len(amb)} bracketed separately" if amb else ""))
    say("  This is NOT the CLV of Lane 2, Lane 3, the liquidity-alert population or the system.")
    say("  The -0.37% AUTO Opportunity figure on 910 liquidity alerts is a different measurement of")
    say("  a different population and the two are never averaged.")

    say()
    say("  Maker fills: every row here is priced as a TAKER. Where the bot's order rested and was")
    say("  hit, the true fee is the maker rate - on Polymarket US a -0.0125 REBATE, which would")
    say("  make that fill better than shown. The tracker carries no maker/taker marker, so this")
    say("  reports the taker side, which is the conservative one, and says so rather than guessing.")

    say()
    say("=" * 74)
    say("THE FILLS   (per-bet money is in the private email only, never this log)")
    say("=" * 74)
    priv(f"  {'day':10s} {'venue':12s} {'lg':6s} {'bet':26s} {'fill':>6s} {'CLV':>8s} {'res':>4s} {'P&L':>10s}")
    for r in sorted(R, key=lambda r: (r["day"], str(r["game"]))):
        priv(f"  {r['day']:10s} {r['book'][:12]:12s} {str(r['lg'] or '')[:6]:6s} "
             f"{str(r['bet'])[:26]:26s} {cl.dec_to_am(cl.am_to_dec(r['am'])):+6.0f} "
             f"{r['clv']:+7.2f}% {str(r['res']):>4s} "
             f"{('$%+.2f' % r['profit']) if r['profit'] is not None else '-':>10s}")

    say()
    say("Actual filled-bet profitability remains the ultimate measure. Positive CLV is evidence of")
    say("pricing value, not proof of realised profitability.")

    # Dec 16 (Peter: automatically flag missing or unmatched records): match every certified/excluded row to Muse's
    # official tracker (her settled rows, copied nightly into the private registry as holds/tracker_results.json).
    muse_flags = muse_match(R, excl)
    for ln_ in muse_flags:
        priv(ln_)
    say(f"  MUSE TRACKER MATCH: {muse_flags[0] if muse_flags else 'not run'}")

    # CLV-WORKS per-row export: one row per graded bot fill, INCLUDING the excluded ones with their
    # reason, so the population can be audited rather than trusted. No stakes, no dollars, no
    # account data, no keys - Peter's export rule.
    xrows = [{
        "day": r["day"], "placed": r["placed"], "fill_type": r["fill_type"], "tracker_source": r["tsrc"],
        "lane": r["lane"], "close_source": "Pinnacle exact line (OddsPapi)" if r["src"] == "oddspapi" else
        "Pinnacle exact line (The Odds API store)", "league": r["lg"], "game": r["game"], "bet": r["bet"],
        "venue": r["book"], "fee_basis": BASIS.get(r["book"], ""),
        "in_headline": 0 if r["book"] in AMBIG else 1,
        "fill_american": r["am"], "fill_raw_decimal": round(r["raw_dec"], 6), "fill_net_decimal": round(r["net_dec"], 6),
        "venue_fee_decimal": round(r["raw_dec"] - r["net_dec"], 6), "order_id": r["oid"],
        "pin_close_line": r["line"] if r["line"] is not None else "",
        "pin_close_novig_prob": round(r["pin_p"], 6), "pin_fair_american": p_to_am(r["pin_p"]),
        "muse_tracker_match": r.get("muse", ""),
        "executed_clv_pct": round(r["clv"], 4),
        "executed_clv_pct_alt_basis": (round(r["clv_alt"], 4) if r["clv_alt"] is not None else ""),
        "beat_close": int(bool(r["beat"])), "result": r["res"],
        "included": 1, "exclusion_reason": "", "fee_model": cs.FEE_MODEL,
        "tracker_row_id": r.get("_id") or "", "muse_tracker_key": r.get("muse_key", ""),
        "play_key": PLAY_OF.get(r.get("_id"), ("", ""))[0], "trigger_utc": PLAY_OF.get(r.get("_id"), ("", ""))[1],
    } for r in sorted(R, key=lambda r: (r["day"], str(r["game"])))] + excl
    note = ("\n\nAttached: one row per graded bot fill, the excluded ones included with their\n"
            "reason, so the population is auditable rather than trusted. No stakes, dollars,\n"
            "balances or keys. fill_net_decimal is net of fees by that venue's basis - see\n"
            "fee_basis: 'money' means the stored price is already dollars-in over dollars-out,\n"
            "'quote' means the venue's fee is applied. in_headline=0 rows are the Kalshi /\n"
            "Polymarket US bracket, where executed_clv_pct_alt_basis is the other reading.")
    try:
        send_csv("Bets EXECUTED CLV - per-row export for CLV-WORKS", "\n".join(L) + note,
                 xrows, f"executed_clv_perrow_{now.astimezone(ET):%Y%m%d_%H%M}.csv")
        print(f"per-row export sent: {len(xrows)} rows ({len(R)} included, {len(excl)} excluded)")
    except Exception as exn:
        print(f"per-row export failed ({type(exn).__name__}) - sending the report as text")
        try:
            ex.send("Bets EXECUTED CLV - Lane 1 fills at the books' own prices", "\n".join(L))
        except Exception as e:
            print(f"email failed ({type(e).__name__})")
    # counts only to the public log
    print(f"executed clv: graded bot fills {len(F)}, verified {len(R)}, "
          f"headline {len(clean)}, bracketed {len(amb)}, excluded {sum(miss.values())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
