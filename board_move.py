#!/usr/bin/env python3
"""BM1 - BOARD + MOVE, Hard Rock MANUAL-PUSH PILOT  (Dec 6, 2026; Peter: "Ok go")

A controlled live experiment, NOT a proven lane. Peter places every play by hand at Hard Rock; nothing here bets.

FROZEN TERMS (Peter, Dec 6 00:53 ET - no re-choosing after forward results start):
  markets   totals in NBA, NFL and NHL, plus NHL moneylines. No spreads, no college football.
  trigger   1  Bets Board money on a side: an alert on the same game, same market, same side, within the last 24 h
            2  Pinnacle's no-vig % at a line moves >= 1.5 pts that way from its 30-minute low/high (1-minute snapshots)
            3  Hard Rock's no-vig % at the SAME line is still >= 1.5 pts behind Pinnacle's current
            pre-game only; one play per game-direction (the first trigger; any later line on that side is the same play)
  size      $100 to win = target $100 net profit after fees (in the push only - never in the repo or the log)
  cap       10 pushes per ET day; after the cap a flag is recorded, not sent
  guard     Peter's manual-bet notes (private registry mirror, as the bot reads them): same side held -> no push;
            other side held -> recorded, not pushed. Unreadable holdings -> no push (fail closed).
            Dec 6: also Peter's open bets in Muse's tracker (positions.tracker_positions), matched by team and date.
  switch    repo variable BM_LIVE=on (Peter flips it). Off -> every flag recorded, nothing sent.
  scorecard every flag logged to board_move_plays.jsonl (append-only); graded separately, never merged into a lane
  review    WARNING, not a stop (Peter, Dec 10 12:17 PM): after 30 distinct SETTLED plays (bot fills + confirmed manual
            bets, actual stakes, payouts and fees), ROI = net realized profit / settled amount risked; below -10% ->
            one warning push. No automatic shutdown - Peter decides. No size change or bot version before ~100 games.
ADDS ADOPTED Dec 6, 2026 ~09:00 ET (Muse's three, as refined by Peter; play #1 kept exactly as executed):
  fair      every push shows the exact line, Hard Rock's price, Pinnacle's no-vig fair price and its time = the MINIMUM
            acceptable price. Never take worse than fair. Another venue only at the SAME line and at fair or better
            after fees. If the line or price moved, re-check fair before betting.
  close     Pinnacle's last pre-game no-vig at the exact line, kept for every flag (board_move_close.json).
            Economic CLV = actual after-fee decimal x closing no-vig probability - 1. A missing close is unknown, never 0;
            coverage is shown as a count ("priced 15 of 18").
  tripwire  after 15 PRICED placed plays, average ECONOMIC CLV below -3% -> one push: review early. The 30-play ROI
            warning is separate and unchanged.
  split     NBA totals / NFL totals / NHL totals / NHL moneylines, each: flags -> pushes -> placed (passed), net units, ROI,
            CLV. A pushed play not taken is logged with ONE reason: price_moved / below_fair_after_fees / discretionary.
  gate      Dec 6 11:26 ET (Peter: "Why am I getting an alert if it's not something I should play"): a trigger is PUSHED
            only when Hard Rock's own price is at fair or better. Otherwise it is recorded as below_fair and not sent.
  bot       Dec 6 11:33 ET (Peter: "If novig at fair or better the bot should play"): with the repo variable
            EXEC_BM1_LIVE=on, a guard-passed trigger is handed to the executor's BM1 lane (status to_bot) and NOT pushed:
            the bot bets the best of its books at fair or better and rests the rest on Novig. "Bot bets it, no alert."
            The 10 a day covers alerts and bot hand-offs together. Off -> the alerts above, unchanged.
            Dec 7 ~7:00 AM: switched OFF on a misread ruling relayed via Muse; back ON 7:30 AM (Peter: "I didn't want this
            off. I want it in" - manual only for Hard Rock, "not if fair or better in other exchanges").
            Dec 6 9:31 PM (Peter): every BM1 Novig bid lives 10 min and is re-posted at Pinnacle's CURRENT fair until
            5 min before the start; triggers 10-60 min out may bid (bids only, no take); any fill ends the rounds.
  units     1u = the target net profit (to-win sizing), so risk per play = 1/(decimal-1) u and ROI = net / risked.
            Dollars never go in the repo (Peter's rule); actual dollars stay in his own records.

Research basis (hr_lag_verify.py verifybreak, Dec 5): the 1-minute causal pre-game watcher, one bet per game-direction,
totals +24.5% on 114, NHL moneylines +20.6% on 54. Unproven by the Nov 27 standard (ranges wide, CLV ~0, markets chosen
after seeing the splits). Probabilities here are no-vig percentages (0-100), as in the test.
Logs print counts only.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
LANE = "BM1"
PLAYS = os.environ.get("BM_PLAYS", "") or "board_move_plays.jsonl"
RESULTS = os.environ.get("BM_RESULTS", "") or "board_move_results.json"
PLACED = os.environ.get("BM_PLACED", "") or "board_move_placed.jsonl"   # Peter's actual placements (venue, net price)
CLOSE = os.environ.get("BM_CLOSE", "") or "board_move_close.json"      # Pinnacle's last pre-game fair, per flag
TRIP = os.environ.get("BM_TRIP", "") or "board_move_trip.json"         # the CLV tripwire fires once
# Dec 17 (Peter): PASSIVE PAPER - triggers that pass Board money and the Pinnacle move but FAIL ONLY the Hard Rock lag.
# Logged from the same feed data (no extra call), graded and closed like BM1 flags; no order, no push, no rule change.
NOLAG = os.environ.get("BM_NOLAG", "") or "board_move_nolag.jsonl"
NOLAG_RESULTS = os.environ.get("BM_NOLAG_RESULTS", "") or "board_move_nolag_results.json"
NOLAG_CLOSE = os.environ.get("BM_NOLAG_CLOSE", "") or "board_move_nolag_close.json"
ROI_STATE = os.environ.get("BM_ROI", "") or "board_move_roi.json"     # the 30-play ROI warning: counts only, fires once
TRIP_N, TRIP_CLV = 15, -3.0
ROI_N, ROI_WARN = 30, -0.10   # Dec 10 (Peter): a WARNING for his decision at 30 distinct settled plays, never a stop
ROI_UNIT = 100.0             # BM1's $100 unit, for the units figure in the warning
FEED = os.environ.get("BM_FEED", "") or "liquidity/alerts.json"
LIVE = (os.environ.get("BM_LIVE") or "off").strip().lower() in ("on", "true", "1", "yes")
BOT = (os.environ.get("EXEC_BM1_LIVE") or "off").strip().lower() == "on"   # Dec 6: the executor's BM1 lane bets it
STATUS = os.environ.get("BM_STATUS", "") or "board_move_status.json"   # Dec 6: shows switch/guard/watch state on main
MIN_PTS = 1.5
WIN = timedelta(minutes=30)
BOARD_BACK = timedelta(hours=24)
CAP = 10
UNIT_TEXT = "target $100 net profit after fees"
WATCH_MAX = int(os.environ.get("BM_WATCH_MAX", "") or "20")
# Dec 9 (operational fix): the odds feed returns Hard Rock under "hardrockbet" - the key every other part of the system
# (HR1 alerts, the odds screen) reads. "hardrockbet_fl" came back EMPTY: from at least Dec 8 06:30 UTC every 5-minute
# window showed Pinnacle lines and 0 Hard Rock lines, so BM1 could not flag (last flag Dec 7 00:55 UTC).
HR = os.environ.get("BM_HR_BOOK", "") or "hardrockbet"
LAST_WIN = {}   # Dec 9: the last 5-minute window's Pinnacle / both-books line counts, written to board_move_status.json
SPORT = {"NBA": "basketball_nba", "NFL": "americanfootball_nfl", "NHL": "icehockey_nhl"}
MARKETS = {"NBA": ("total",), "NFL": ("total",), "NHL": ("total", "moneyline")}
# Dec 10, 11:39 AM ET (Peter: "NHL totals: OFF for live execution and manual play pushes. Continue paper capture and
# grading. ... No automatic restart of NHL totals."). The corrected backtest put NHL totals at 4-12, -49.4% on 16. They are
# still WATCHED, FLAGGED and GRADED (MARKETS above is unchanged), but a flag in a paused market gets status "paused_paper":
# never handed to the bot, never pushed, never on the phone, and it does not use the 10-a-day cap. Nothing switches this
# back on: removing a market from here is a code change that needs Peter's approval. A PROSPECTIVE configuration - every
# flag before PAUSE_FROM keeps the status it had, so the historical and forward splits are untouched.
PAUSED = {("NHL", "total")}
PAUSE_FROM = "2026-12-10T16:39:00Z"   # Peter's approval time (11:39 AM ET); CONFIG_EPOCHS records the deploy
CONFIG_EPOCHS = [   # BM1 live configurations, oldest first - every report splits forward results by these
    {"id": "v1", "from_utc": "2026-12-06T05:53:00Z", "markets_live": "NBA/NFL/NHL totals + NHL moneylines",
     "note": "Dec 6 frozen terms (Peter 00:53 ET)"},
    {"id": "v2", "from_utc": PAUSE_FROM, "markets_live": "NBA/NFL totals + NHL moneylines; NHL totals paper only",
     "note": "Dec 10 (Peter 11:39 AM ET): NHL totals paused for live and manual; paper capture and grading continue"},
]


def config_epoch(utc):
    """The BM1 configuration id in force at a flag's time ('v1', 'v2', ...)."""
    cur = None
    for c in CONFIG_EPOCHS:
        if str(utc or "") >= c["from_utc"]:
            cur = c["id"]
    return cur


# Dec 10 (Peter, item 6: "Immediately alert me to missing or stale data, degraded coverage or execution failures. A
# successful workflow does not mean the strategy is working. Distinguish zero qualifying triggers from an inability to
# evaluate triggers."). Every 5-minute window the watcher checks its OWN inputs - odds calls, Pinnacle, Hard Rock, the
# Board read, provider update times and how many trigger evaluations actually ran - and alerts at once when it cannot
# evaluate. A problem must show in two windows in a row (one bad window is a blip); a recovery is sent once.
# Monitoring only: nothing here changes a trigger, a flag, a price or an order.
HEALTH_PIN_STALE_MIN = 60    # the NEWEST Pinnacle update across every watched game older than this = Pinnacle stale
HEALTH_HR_STALE_MIN = 120    # same for Hard Rock (it moves less often than Pinnacle)
HEALTH_MIN_PIN = 10          # Pinnacle lines needed in a window before "Hard Rock has none of them" is judged
HEALTH_MIN_GAMES = 2         # games Pinnacle quotes in a live market before "Hard Rock has none of them" is judged


def new_window():
    """The counters of one 5-minute window."""
    return {"games_with_both": set(), "pin_lines": 0, "shared_lines": 0, "snaps": 0, "calls": 0, "errors": 0,
            "evals": 0, "pin_lu": None, "hr_lu": None, "cov": {}}


def window_note(w, d, lg, snap, hist, now, eid=None):
    """Add one odds response to the window: provider update times, per-market coverage and how many trigger
    evaluations had all three inputs (a Pinnacle line with 30-minute history, a Hard Rock price at that line, Board
    money on the game). Pure apart from w."""
    for bk in (d or {}).get("bookmakers") or []:
        # Dec 10: the provider's update time sits on each MARKET (sharp_monitor.quote_lu reads it there first); the
        # bookmaker-level field came back empty on the first live windows, so freshness read "None". Newest of both.
        lus = [t for t in [tp(bk.get("last_update"))] + [tp(m.get("last_update")) for m in bk.get("markets") or []] if t]
        lu = max(lus) if lus else None
        slot = "pin_lu" if bk.get("key") == "pinnacle" else ("hr_lu" if bk.get("key") in (HR, "hardrockbet") else None)
        if slot and lu and (w[slot] is None or lu > w[slot]):
            w[slot] = lu
    pin, hr = snap.get("pinnacle") or {}, snap.get(HR) or snap.get("hardrockbet") or {}
    eid = eid or (d or {}).get("id")
    for mk in MARKETS.get(lg, ()):
        c = w["cov"].setdefault(f"{lg} {mk}", [set(), set()])
        keys = [k for k in pin if k[0] == mk]
        if keys:
            c[0].add(eid)
        if any(k in hr for k in keys):
            c[1].add(eid)
    w["evals"] += sum(1 for k in pin if k[0] in MARKETS.get(lg, ()) and k in hr and hist.get(k))


def window_health(w, watching, board_read_ok, now):
    """(blocking, degraded): [(key, text)] for one finished window. Blocking = BM1 cannot evaluate its triggers at
    all; degraded = one book or market is missing while the rest is still evaluated. Pure."""
    blk, deg = [], []
    if not board_read_ok:
        blk.append(("board", "the Bets Board feed is unreadable, so the games to watch cannot be chosen"))
    if not watching:
        return blk, deg               # nothing to watch is a real zero (no Board-money games in the next 36 h)
    c, e = w.get("calls", 0), w.get("errors", 0)
    if c == 0:
        blk.append(("calls", f"no odds calls in the last 5 minutes while watching {watching} games"))
        return blk, deg
    if e >= c:
        blk.append(("calls", f"every odds call failed ({e} of {c})"))
        return blk, deg
    if not w.get("pin_lines"):
        blk.append(("pinnacle", f"Pinnacle missing: 0 lines in {c - e} odds responses"))
        return blk, deg
    if w["pin_lines"] >= HEALTH_MIN_PIN and not w.get("shared_lines"):
        blk.append(("hardrock", f"Hard Rock missing: 0 of {w['pin_lines']} Pinnacle lines have a Hard Rock price"))
    else:
        for name, (pg, bg) in sorted((w.get("cov") or {}).items()):
            if len(pg) >= HEALTH_MIN_GAMES and not bg:
                deg.append((f"cov {name}", f"Hard Rock missing on {name}: 0 of {len(pg)} games Pinnacle quotes"))
    for slot, book, lim, out in (("pin_lu", "Pinnacle", HEALTH_PIN_STALE_MIN, blk),
                                 ("hr_lu", "Hard Rock", HEALTH_HR_STALE_MIN, deg)):
        t = w.get(slot)
        if t is not None and (now - t) > timedelta(minutes=lim):
            out.append((f"stale {book}", f"{book} stale: its newest update on any watched game is "
                                         f"{round((now - t).total_seconds() / 60)} min old"))
    for slot, book in (("pin_lu", "Pinnacle"), ("hr_lu", "Hard Rock")):
        if w.get("snaps") and w.get(slot) is None:
            deg.append((f"unmeasured {book}", f"{book} freshness not measured: no provider update time in "
                                              f"{w.get('snaps')} odds responses"))
    if w.get("shared_lines") and not w.get("evals") and w.get("snaps", 0) > len(w.get("games_with_both") or ()):
        blk.append(("evals", "0 trigger evaluations although both books were quoted"))
    return blk, deg


def window_summary(w, now):
    """The window as plain counts for the log and board_move_status.json (no prices, no money)."""
    age = lambda t: None if t is None else round((now - t).total_seconds() / 60)
    return {"odds_calls": w.get("calls", 0), "odds_errors": w.get("errors", 0), "evaluations": w.get("evals", 0),
            "pinnacle_newest_update_min": age(w.get("pin_lu")), "hardrock_newest_update_min": age(w.get("hr_lu")),
            "coverage": {k: f"{len(b)}/{len(p)} games both books" for k, (p, b) in sorted((w.get("cov") or {}).items())}}


_BOOK = {"board": "Bets Board feed", "calls": "The Odds API", "pinnacle": "Pinnacle", "hardrock": "Hard Rock",
         "stale Pinnacle": "Pinnacle", "stale Hard Rock": "Hard Rock", "unmeasured Pinnacle": "Pinnacle",
         "unmeasured Hard Rock": "Hard Rock"}


def window_doc(blk, deg, ws, watched, now):
    """The window as the lane-health monitor reads it (pure). Problems carry book and market; a coverage gap on a PAUSED
    market (NHL totals since Dec 10) is PAPER capture, kept apart from the live lane's problems."""
    def one(k, t, sev):
        mk = k[4:] if k.startswith("cov ") else ("all BM1 markets" if k == "hardrock" else None)
        return {"code": k, "text": t, "sev": sev, "book": "Hard Rock" if k.startswith("cov ") else _BOOK.get(k),
                "market": mk}
    paper = [one(k, t, "paper") for k, t in deg if k.startswith("cov ") and tuple(k[4:].split(" ", 1)) in PAUSED]
    live = [one(k, t, "fail") for k, t in blk] + [one(k, t, "unver" if k.startswith("unmeasured ") else "degr")
                                                  for k, t in deg
                                                  if not (k.startswith("cov ") and tuple(k[4:].split(" ", 1)) in PAUSED)]
    state = ("UNABLE TO EVALUATE" if any(p["sev"] == "fail" for p in live) else
             "DEGRADED" if any(p["sev"] == "degr" for p in live) else
             "EVALUATING (freshness not measured)" if live else
             "EVALUATING" if watched else "NOTHING TO WATCH (a real zero)")
    return dict(ws, written_utc=iso(now), watched=watched, state=state, problems=live, paper=paper,
                run_id=os.environ.get("GITHUB_RUN_ID"))


def health_step(state, blk, deg, now_et):
    """(message or None, new state). A problem alerts only when it was also in the previous window; each change
    alerts once; one RECOVERED when every alerted problem has cleared. Pure. message = (title, text)."""
    probs = blk + deg
    keys = {k for k, _ in probs}
    prev, alerted = set((state or {}).get("prev") or []), set((state or {}).get("alerted") or [])
    confirmed = keys & prev
    msg, now_alerted = None, (alerted & keys)
    if confirmed - alerted:
        bk = {k for k, _ in blk}
        txt = "; ".join(t for k, t in probs if k in confirmed or k in now_alerted)
        if confirmed & bk or now_alerted & bk:
            msg = ("BM1 CAN'T EVALUATE", f"BM1 CANNOT EVALUATE its triggers: {txt}.\nZero BM1 flags mean nothing until "
                   f"this clears. Watcher check {now_et:%-I:%M %p} ET.")
        else:
            msg = ("BM1 COVERAGE DEGRADED", f"BM1 coverage degraded: {txt}.\nEverything else is still evaluated. "
                   f"Watcher check {now_et:%-I:%M %p} ET.")
        now_alerted = now_alerted | confirmed
    elif alerted and not (alerted & keys):
        msg = ("BM1 RECOVERED", f"BM1 RECOVERED: evaluating again as of {now_et:%-I:%M %p} ET "
                                f"(was: {', '.join(sorted(alerted))}).")
    return msg, {"prev": sorted(keys), "alerted": sorted(now_alerted)}


# Dec 6 (Peter: "Can we find a place for tennis and mma?" -> "Go"): MMA has no price history in our OddsPapi plan, so
# build one. Every watcher minute: ONE Odds API call for all UFC/MMA events (fight winner, Pinnacle + Hard Rock FL),
# archived with the minute odds (bm1-odds artifact). About 1 credit a call. Research only - nothing is pushed or bet.
MMA_KEY = "mma_mixed_martial_arts"
MMA_CAPTURE = (os.environ.get("BM_MMA") or "on").strip().lower() not in ("off", "0", "false", "no")
STOP = {"total", "points", "vs", "the", "fc", "goals", "runs", "game"}


# ------------------------------------------------------------------ pure pieces (tested)
def novig(a, b):
    """No-vig % for the side priced `a` (decimal odds), from a two-sided quote."""
    if not a or not b or a <= 1 or b <= 1:
        return None
    pa, pb = 1 / a, 1 / b
    return 100 * pa / (pa + pb)


def am(dec):
    return int(round((dec - 1) * 100)) if dec >= 2 else int(round(-100 / (dec - 1)))


def words(s):
    return {w for w in str(s or "").lower().replace(".", " ").replace(":", " ").replace("@", " ").split()
            if len(w) > 2 and w not in STOP}


def parse_event(ev):
    """{book: {key: entry}}: key ("total", line) -> {"p": P(Over) %, "Over": dec, "Under": dec}
                              key ("moneyline",) -> {"p": P(home) %, "home": dec, "away": dec}"""
    out = {}
    home, away = ev.get("home_team"), ev.get("away_team")
    for bk in ev.get("bookmakers") or []:
        b = out.setdefault(bk.get("key"), {})
        for m in bk.get("markets") or []:
            if m.get("key") in ("totals", "alternate_totals"):
                by = {}
                for o in m.get("outcomes") or []:
                    if o.get("point") is not None and o.get("name") in ("Over", "Under"):
                        by.setdefault(float(o["point"]), {})[o["name"]] = float(o["price"])
                for ln, d in by.items():
                    p = novig(d.get("Over"), d.get("Under"))
                    if p is not None and ("total", ln) not in b:        # the featured line wins a duplicate
                        b[("total", ln)] = {"p": p, "Over": d["Over"], "Under": d["Under"]}
            elif m.get("key") == "h2h":
                pr = {o.get("name"): float(o["price"]) for o in m.get("outcomes") or [] if o.get("price")}
                if home in pr and away in pr and len(pr) == 2:
                    b[("moneyline",)] = {"p": novig(pr[home], pr[away]), "home": pr[home], "away": pr[away]}
    return out


def detect(hist, now, p_now):
    """The test's 1-minute path move: Pinnacle now vs its low/high over snapshots in [now-30m, now).
    (+1 = up, -1 = down, p_open, t_open) or None."""
    w = [(t, p) for t, p in hist if now - WIN <= t < now and p is not None]
    if p_now is None or not w:
        return None
    lo, hi = min(w, key=lambda z: z[1]), max(w, key=lambda z: z[1])
    up, dn = p_now - lo[1], hi[1] - p_now
    if max(up, dn) < MIN_PTS:
        return None
    return (1, lo[1], lo[0]) if up >= dn else (-1, hi[1], hi[0])


def side_of(key, d, ev):
    if key[0] == "total":
        return "OVER" if d > 0 else "UNDER"
    return ev["home_team"] if d > 0 else ev["away_team"]


def board_match(alert, ev, lg):
    """Does this board alert belong to this event? League, start within 3 h, a team word on EACH side."""
    if alert.get("league") != lg:
        return False
    st, cs = tp(alert.get("start_utc")), tp(ev.get("commence_time"))
    if st and cs and abs((st - cs).total_seconds()) > 3 * 3600:
        return False
    g = words(alert.get("game"))
    return bool(g & words(ev.get("home_team"))) and bool(g & words(ev.get("away_team")))


def board_side(alert, ev):
    """OVER / UNDER, or the event's team name for a moneyline alert; None if it cannot be told."""
    if alert.get("market") == "total":
        s = str(alert.get("side") or "").upper()
        return s if s in ("OVER", "UNDER") else None
    w = words(alert.get("side"))
    h, a = len(w & words(ev["home_team"])), len(w & words(ev["away_team"]))
    return ev["home_team"] if h > a else (ev["away_team"] if a > h else None)


def board_ok(alerts, ev, lg, market, side, now):
    """The newest board alert on this game, market and side within the 24 h before now, else None."""
    best = None
    for a in alerts:
        t = tp(a.get("alerted_utc"))
        if not t or not (now - BOARD_BACK <= t <= now) or a.get("market") != market:
            continue
        if board_match(a, ev, lg) and board_side(a, ev) == side and (best is None or t > tp(best["alerted_utc"])):
            best = a
    return best


# FIELD REFERENCE (Dec 17, Muse: the asymmetry was undocumented and produced one wrong published figure).
#   board_move_plays.jsonl / board_move_nolag.jsonl: pin_p, pin_p_open and hr_p are NOT side-adjusted. They are
#     P(Over) for totals and P(home) for moneylines, whatever side was bet. An Under or an away bet's own % is
#     100 - the stored value (side_p / side_pct below). fair_dec / fair_price ARE for the side bet.
#   board_move_close.json / board_move_nolag_close.json: p_side IS side-adjusted (the bet side's own no-vig %).
# Names are kept as they are because existing readers depend on them; convert with side_p, never by hand.
def side_p(p, key, side, home):
    """No-vig % for the side bet, from the stored P(Over) / P(home)."""
    if p is None:
        return None
    return p if (side == "OVER" if key[0] == "total" else side == home) else 100 - p


def clv(dec, p_close):
    """% value of the price taken against the close's fair probability (for the side)."""
    return None if not dec or p_close is None else 100 * (dec * p_close / 100 - 1)


def tripwire(clvs):
    """(fire, mean): fire once TRIP_N placed plays have a close and their average CLV is worse than TRIP_CLV."""
    xs = [c for c in clvs if c is not None]
    if len(xs) < TRIP_N:
        return False, (sum(xs) / len(xs) if xs else None)
    m = sum(xs) / len(xs)
    return m < TRIP_CLV, m


def score(xs):
    """[(decimal, 'W'/'L'/'P'/None)] -> text. To-win sizing: 1u = target net profit, risk = 1/(dec-1) u.
    ROI = net / risked, with a 95% range (ratio estimator). Ungraded plays are left out."""
    g = [(1 / (d - 1), w) for d, w in xs if d and d > 1 and w in ("W", "L", "P")]
    if not g:
        return "graded 0"
    pr = [(1.0 if w == "W" else (-r if w == "L" else 0.0), r) for r, w in g]
    net, risk = sum(p for p, _ in pr), sum(r for _, r in pr)
    m = net / risk
    n = len(pr)
    W, L, P = (sum(1 for _, w in g if w == c) for c in "WLP")
    if n > 1:
        se = (sum((p - m * r) ** 2 for p, r in pr) / (n - 1) / n) ** .5 / (risk / n)
        rng = f" [{100 * (m - 1.96 * se):+.1f},{100 * (m + 1.96 * se):+.1f}]"
    else:
        rng = ""
    return f"graded {n} {W}-{L}-{P} net {net:+.2f}u on {risk:.2f}u risked ROI {100 * m:+.1f}%{rng}"


def playable(row):
    """Peter's gate: push only when Hard Rock's posted price is at Pinnacle's no-vig fair or better."""
    return row.get("fair_dec") is not None and row["hr_dec"] >= row["fair_dec"]


def side_pct(row, p):
    """A stored P(Over) / P(home) shown for the side bet, so an Under reads as the Under's own %."""
    return p if (row["side"] == "OVER" if row["market"] == "total" else row["side"] == row["game"].split(" @ ", 1)[1]) \
        else 100 - p


def fair_line(row):
    """The push's price rule: 'fair -103 (1.97x)'; and whether Hard Rock is already worse than fair."""
    return f"{row['fair_price']:+d} ({row['fair_dec']:.2f}x)", row["hr_dec"] < row["fair_dec"]


def gkey(r):
    return "|".join(map(str, r["gd"]))


def rkey(r):
    return ("total", float(r["line"])) if r["market"] == "total" else ("moneyline",)


def bet_text(key, side, dec):
    if key[0] == "total":
        ln = key[1]
        return f"{'Over' if side == 'OVER' else 'Under'} {ln:g} ({am(dec):+d})"
    return f"{side} ML ({am(dec):+d})"


def check(ev, lg, snap, hist, alerts, now, played, near=None, nolag_played=()):
    """Every play this snapshot produces: [(key, side, row)] - pure, no I/O. With `near` (a list), triggers that pass
    Board money and the Pinnacle move but fail only the Hard Rock lag are appended to it as paper rows (Dec 17)."""
    if not tp(ev.get("commence_time")) or now >= tp(ev["commence_time"]):
        return []                                                   # pre-game only
    pin = snap.get("pinnacle") or {}
    hr = snap.get(HR) or snap.get("hardrockbet") or {}          # Peter's book is Hard Rock FL
    out = []
    for key, e in pin.items():
        market = key[0]
        if market not in MARKETS[lg]:
            continue
        mv = detect(hist.get(key) or [], now, e["p"])
        if not mv:
            continue
        d, p0, t0 = mv
        side = side_of(key, d, ev)
        gd = (ev["id"], market, side)                               # one play per game-direction
        if gd in played or any(o[2]["gd"] == list(gd) for o in out):
            continue
        h = hr.get(key)
        behind = None if (not h or h.get("p") is None) else (e["p"] - h["p"]) * d
        if behind is None or behind < MIN_PTS:
            # Dec 17: Board money + Pinnacle move met, Hard Rock lag not met -> passive paper row only
            if near is not None and gd not in nolag_played and not any(n["gd"] == list(gd) for n in near):
                b = board_ok(alerts, ev, lg, "total" if market == "total" else "moneyline", side, now)
                if b:
                    near.append(nolag_row(ev, lg, key, side, e, p0, t0, h, behind, b, now, gd))
            continue
        b = board_ok(alerts, ev, lg, "total" if market == "total" else "moneyline", side, now)
        if not b:
            continue
        dec = h["Over" if side == "OVER" else "Under"] if market == "total" else \
            h["home" if side == ev["home_team"] else "away"]
        fp = side_p(e["p"], key, side, ev["home_team"])
        out.append((key, side, {
            "utc": iso(now), "lane": LANE, "league": lg, "event_id": ev["id"], "gd": list(gd),
            "game": f"{ev['away_team']} @ {ev['home_team']}", "start_utc": ev["commence_time"],
            "market": market, "side": side, "line": key[1] if market == "total" else None,
            "bet": bet_text(key, side, dec), "hr_dec": round(dec, 4), "hr_price": am(dec),
            "pin_p": round(e["p"], 2), "pin_p_open": round(p0, 2), "pin_open_utc": iso(t0),
            "hr_p": round(h["p"], 2), "behind_pts": round(behind, 2),
            "fair_dec": round(100 / fp, 4), "fair_price": am(100 / fp),
            "board_utc": b.get("alerted_utc"), "board_book": b.get("book")}))
    return out


def nolag_row(ev, lg, key, side, e, p0, t0, h, behind, b, now, gd):
    """One passive-paper row: everything BM1 records, the Hard Rock lag that failed, and the Board alert's own venue price
    after its fee (the only exchange price in the existing feed). Pure."""
    market = key[0]
    fp = side_p(e["p"], key, side, ev["home_team"])
    hr_dec = None
    if h:
        try:
            hr_dec = h["Over" if side == "OVER" else "Under"] if market == "total" else h["home" if side == ev["home_team"] else "away"]
        except (KeyError, TypeError):
            hr_dec = None
    bk, bam = str(b.get("book") or "").lower(), b.get("price_american")
    bnet = None
    try:
        import exchange_lag as el
        bdec = 1 + (float(bam) / 100 if float(bam) > 0 else 100 / -float(bam))
        bnet = round(el.eff({"novig": "novig.us", "polymarket_us": "polymarket.us"}.get(bk, bk), bdec, league=lg), 4)
    except Exception:
        pass
    return {"utc": iso(now), "lane": "BM1-NOLAG", "status": "paper_no_hr_lag", "league": lg, "event_id": ev["id"],
            "gd": list(gd), "game": f"{ev['away_team']} @ {ev['home_team']}", "start_utc": ev["commence_time"],
            "market": market, "side": side, "line": key[1] if market == "total" else None,
            "pin_p": round(e["p"], 2), "pin_p_open": round(p0, 2), "pin_open_utc": iso(t0),
            "fair_dec": round(100 / fp, 4) if fp else None, "fair_price": am(100 / fp) if fp else None,
            "hr_p": round(h["p"], 2) if h and h.get("p") is not None else None,
            "hr_dec": round(hr_dec, 4) if hr_dec else None, "hr_price": am(hr_dec) if hr_dec else None,
            "hr_lag_pts": round(behind, 2) if behind is not None else None, "hr_lag_needed": MIN_PTS,
            "board_utc": b.get("alerted_utc"), "board_book": b.get("book"), "board_price": bam,
            "board_line": b.get("line"), "board_net_dec": bnet, "config": config_epoch(iso(now))}


def et_day(s):
    return tp(s).astimezone(ET).strftime("%Y-%m-%d")


def pushes_today(rows, now):
    d = now.astimezone(ET).strftime("%Y-%m-%d")
    return sum(1 for r in rows if r.get("status") in ("pushed", "to_bot") and et_day(r["utc"]) == d)   # shared 10 a day


def hold_status(row, held):
    """'same' / 'other' / None against Peter's manual-bet holds, keyed the way executor.derive_key keys them."""
    sport, game = row["league"], row["game"]
    if row["market"] == "total":
        k = f"{sport}|{game}|total|{row['side']}"
        ko = f"{sport}|{game}|total|{'UNDER' if row['side'] == 'OVER' else 'OVER'}"
    else:
        away, home = game.split(" @ ", 1)
        k = f"{sport}|{game}|side|{row['side']}"
        ko = f"{sport}|{game}|side|{home if row['side'] == away else away}"
    if held.get(k) == "duplicate":
        return "same"
    if held.get(ko) == "duplicate" or held.get(k) == "conflict":
        return "other"
    return None


def tracker_status(row, trk):
    """'same' / 'other' / None against Peter's open tracker bets, matched by team and date (positions.conflict)."""
    import positions
    away, home = row["game"].split(" @ ", 1)
    teams = [away, home]
    side = row["side"] if row["market"] == "total" else teams.index(row["side"])
    c = positions.conflict({"sport": row["league"], "start_utc": row["start_utc"]},
                           "total" if row["market"] == "total" else "moneyline", side, teams, {"tracker": trk or []})
    return None if not c else ("same" if c[0] == "duplicate" else "other")


def tp(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ I/O
def load_rows():
    try:
        return [json.loads(x) for x in open(PLAYS) if x.strip()]
    except FileNotFoundError:
        return []


def load_nolag():
    try:
        return [json.loads(x) for x in open(NOLAG) if x.strip()]
    except FileNotFoundError:
        return []


def load_json(path):
    try:
        return json.load(open(path))
    except Exception:
        return {}


def append_row(row):
    with open(PLAYS, "a") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def merge_lines(path, ours):
    """Dec 7: the placed log is NOT written by BM1 alone - Peter's manual plays are added to it on main while a
    330-minute watcher is running, and laying the watcher's start-of-run copy back deleted them twice (16:20 and
    03:05 UTC, Dec 6-7). It is append-only, so keep upstream's lines in order and add ours that upstream lacks."""
    try:
        up = [x for x in open(path).read().splitlines() if x.strip()]
    except FileNotFoundError:
        up = []
    seen = set(up)
    extra = [x for x in ours.splitlines() if x.strip() and x not in seen]
    out = up + extra
    return "\n".join(out) + "\n" if out else ""


def git_sync(msg):
    """Publish the plays and results files (prices and counts only - no stakes). The repo's proven pattern under
    commit contention (sharp-monitor.yml's publish step): fetch, reset hard to origin, lay our files back, commit, push,
    retry. Save-over-upstream is correct: only BM1 writes these two files and its runs are serial."""
    keep = {}
    for f in (PLAYS, RESULTS, STATUS, PLACED, CLOSE, TRIP, ROI_STATE, NOLAG, NOLAG_RESULTS, NOLAG_CLOSE):
        try:
            keep[f] = open(f).read()
        except FileNotFoundError:
            pass
    for i in range(6):
        subprocess.run(["git", "fetch", "-q", "origin", "main"], capture_output=True)
        subprocess.run(["git", "reset", "-q", "--hard", "origin/main"], capture_output=True)
        for f, txt in keep.items():
            if f == PLACED:
                txt = merge_lines(f, txt)
            open(f, "w").write(txt)
        subprocess.run(["git", "add"] + list(keep), capture_output=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
            return True
        subprocess.run(["git", "commit", "-q", "-m", msg], capture_output=True)
        if subprocess.run(["git", "push", "-q", "origin", "HEAD:main"], capture_output=True).returncode == 0:
            return True
        time.sleep(3 * (i + 1))
    print(f"{LANE}: plays file could NOT be published after 6 attempts")
    return False


def board_alerts():
    """The Bets Board feed as the test read it (liquidity/alerts.json), freshest copy on main."""
    subprocess.run(["git", "fetch", "-q", "origin", "main"], capture_output=True)
    r = subprocess.run(["git", "show", f"origin/main:{FEED}"], capture_output=True, text=True)
    try:
        d = json.loads(r.stdout if r.returncode == 0 else open(FEED).read())
    except Exception:
        return None
    rows = d if isinstance(d, list) else (d.get("alerts") or [])
    return [a for a in rows if a.get("league") in SPORT and a.get("market") in ("total", "moneyline")]


def manual_holds():
    """Peter's manual-bet holds from the private registry mirror, accounted exactly as the executor does.
    None when unreadable - the caller then withholds pushes (fail closed)."""
    try:
        import executor as ex
        import registry
        notes = registry.manual_notes()
        if notes is None:
            return None
        import manual_over           # Dec 30 (Peter): a game that is over never blocks a new play
        held = {}
        for n in manual_over.live_notes(notes):
            d = n if isinstance(n, dict) else None
            if d is None:
                try:
                    d = json.loads(str(n).split("MANUAL:", 1)[-1])
                except Exception:
                    continue
            ex._apply_manual(d, held)
        return held
    except Exception as e:
        print(f"BM1: manual holds unreadable ({type(e).__name__})")
        return None


# Dec 7 (Peter, 8:10 AM: "BM1 I WANT TO SEE THE ALERT NO MATTER WHAT"). Every flag reaches his phone from the watcher
# itself, whatever happens next: a flag handed to the bot says the bot is on it (its outcome follows from the executor),
# and a flag that is not played says why. Only the master switch (BM_LIVE off) stays silent.
# Dec 7 (Peter, MANDATORY TELEGRAM CLARITY): every BM1 alert leads with one of four headings and shows the original
# ALERT PRICE, the PINNACLE FAIR PRICE, the BEST AVAILABLE price and the STATUS - here, at the hand-off; the executor
# sends the next alert (order working, filled, manual play or no play) the moment it knows.
HEAD = {"manual": "\U0001F7E2 MANUAL PLAY \u2014 ACTION REQUIRED", "filled": "\U0001F916 BOT FILLED \u2014 DO NOT BET",
        "working": "\U0001F7E1 BOT ORDER WORKING \u2014 DO NOT BET", "none": "\U0001F534 NO PLAY \u2014 DO NOT BET"}
NOTE = {
    "to_bot": ("working", "The bot is checking ProphetX, Kalshi, Polymarket US and Novig now for the best price after "
                          "fees - Pinnacle fair or better first, never worse than the alert price. Its next alert says "
                          "BOT FILLED, BOT ORDER WORKING, MANUAL PLAY (you bet it) or NO PLAY."),
    "held_same_side": ("none", "You already hold this side - nothing placed, nothing for you to do."),
    "held_other_side": ("none", "You hold the OTHER side of this game - nothing placed, nothing for you to do."),
    "holds_unreadable": ("none", "Your open bets could not be read, so nothing was placed (fail closed)."),
    "cap": ("none", "The 10-a-day BM1 cap is reached - nothing placed."),
    "below_fair": ("none", "Hard Rock's price is below Pinnacle fair (bot switched off) - nothing placed."),
}


def lines4(row, best, status):
    """ALERT PRICE / FAIR PRICE / BEST AVAILABLE / STATUS for a flag."""
    at = tp(row["utc"]).astimezone(ET)
    nm = row["bet"].split(" (")[0]
    return (f"ALERT PRICE: {nm} {row['hr_price']:+d} (Hard Rock, {at:%-I:%M %p} ET)\n"
            f"FAIR PRICE: {row['fair_price']:+d} (Pinnacle no-vig, {at:%-I:%M %p} ET)\n"
            f"BEST AVAILABLE: {best}\n"
            f"STATUS: {status}")


def push(row, status=None):
    """The phone alert for a flag. status None = the manual BET push (bot switched off); otherwise a NOTE status."""
    import sharp_monitor as sm
    s = tp(row["start_utc"]).astimezone(ET)
    ln = f"line {row['line']:g}" if row["market"] == "total" else "moneyline"
    nm = row["bet"].split(" (")[0]
    why = (f"{row['league']} {'total' if row['market'] == 'total' else 'moneyline'} - Bets Board money on {nm}, "
           f"then Pinnacle {nm} {side_pct(row, row['pin_p_open']):.1f}% -> {side_pct(row, row['pin_p']):.1f}% (30 min); "
           f"Hard Rock {side_pct(row, row['hr_p']):.1f}% ({row['behind_pts']:.1f} pts behind).")
    if status in NOTE:
        kind, txt = NOTE[status]
        if kind == "none":
            # Dec 13 (Peter: "alert me with live plays no matter what, not ones that I'm not supposed to play"): a NO PLAY
            # asks nothing of him - held side, cap, below fair. Logged here and counted by the caller, not pushed.
            print(f"BM1 flag {status}: not pushed (nothing to act on)")
            return
        best = (f"Hard Rock {row['hr_price']:+d} - the bot's venues are being checked now" if status == "to_bot"
                else f"Hard Rock {row['hr_price']:+d} (the bot's venues were not checked)")
        body = (f"{lines4(row, best, txt)}\n{why}\n{row['league']} {row['game']}, {ln}. Starts {s:%-I:%M %p} ET.")
        sm.notify(f"{HEAD[kind]}: {LANE} {nm}", body, headline=f"{HEAD[kind]}: {row['game']} - {nm}",
                  extra_tags=("mag",), live=True)
        return
    hr_txt = f"Hard Rock {row['hr_price']:+d}"
    body = (f"YOU NEED TO PLACE THIS.\n"
            f"{lines4(row, hr_txt, 'MANUAL PLAY - the bot is switched off; you place it at Hard Rock')}\n"
            f"BOOK: Hard Rock\nBET: {nm} - {ln}, this exact line only\n"
            f"MINIMUM PRICE: {row['hr_price']:+d} (the alert price). A worse number or a worse price = NO BET.\n"
            f"SIZE: {UNIT_TEXT}. Starts {s:%-I:%M %p} ET.\n{why}\n"
            f"Tell Claude placed (venue, price) or passed (reason).")
    sm.notify(f"{HEAD['manual']}: {LANE} {nm}", body,
              headline=f"{HEAD['manual']}: {row['game']} - {nm} @ Hard Rock | min {row['hr_price']:+d}",
              extra_tags=("mag",), live=True)
    try:   # Dec 14 (Peter: "Anything manual goes there"): copy to the Manual Alerts chat
        import manual_chat
        manual_chat.send(f"{HEAD['manual']}: {row['game']} - {nm} @ Hard Rock | min {row['hr_price']:+d}\n{body}")
    except Exception:
        pass


# ------------------------------------------------------------------ watcher
def odds_get(path, params):
    """(body, cost of THIS call). The Odds API's x-requests-last header is the call's own cost; the remaining-credits
    difference also counts every other workflow on the same key, so it overstates this lane's spend."""
    import urllib.request
    import sharp_monitor as sm
    url = f"{sm.API}{path}?{urllib.parse.urlencode(dict(params, apiKey=sm.KEY))}"
    with urllib.request.urlopen(url, timeout=30) as r:
        last = r.headers.get("x-requests-last")
        return json.loads(r.read().decode()), (int(float(last)) if last is not None else None)


def run(minutes):
    import sharp_monitor as sm
    t_end = time.time() + minutes * 60
    rows = load_rows()
    played = {tuple(r["gd"]) for r in rows}
    nolag_rows = load_nolag()
    nolag_played = {tuple(r["gd"]) for r in nolag_rows}
    try:
        close = json.load(open(CLOSE))
    except Exception:
        close = {}
    open_close = set()            # flags still pre-game; a kickoff finalizes the close and publishes it
    mma = {"calls": 0, "events": 0, "errors": 0}
    hist = {}                      # (event_id, key) -> [(t, p)] Pinnacle, last 35 minutes
    events, alerts, last_ref = {}, [], 0
    calls = credits = new = 0
    seen = new_window()            # proof the data is flowing - and, since Dec 10, the window's health check
    prev_watching = None
    print(f"{LANE}: watcher start, switch {'ON' if LIVE else 'OFF (record only)'}, {len(rows)} rows on file", flush=True)
    h0 = manual_holds()           # the guard fails closed, so an unreadable store must be LOUD at start, not discovered later
    print(f"{LANE}: manual-hold guard " + (f"readable ({len(h0)} held keys)" if h0 is not None else
                                           "UNREADABLE - every flag would be withheld"), flush=True)
    status = {"run_started_utc": iso(datetime.now(timezone.utc)),
              "switch": ("BOT - the executor bets or bids it and alerts you (MANUAL PLAY when it is yours)" if BOT else
                         "ON - pushing" if LIVE else "OFF - record only"),
              "guard": "readable" if h0 is not None else "UNREADABLE (pushes withheld)", "cap_per_day": CAP}

    def write_status(extra):
        status.update(extra, updated_utc=iso(datetime.now(timezone.utc)))
        json.dump(status, open(STATUS, "w"), indent=1, sort_keys=True)
    write_status({"watching": 0})
    git_sync(f"{LANE}: watcher started (switch {'ON' if LIVE else 'OFF'})")
    last_status = time.time()
    while time.time() < t_end:
        tick = time.time()
        now = datetime.now(timezone.utc)
        if now.astimezone(ET).hour < 7 and not os.environ.get("BM_ANY_HOUR"):
            seven = now.astimezone(ET).replace(hour=7, minute=0, second=0, microsecond=0)
            wait = (seven - now.astimezone(ET)).total_seconds()
            if time.time() + wait >= t_end:
                print(f"{LANE}: before 7:00 ET and this run ends first - stopping", flush=True)
                return True
            print(f"{LANE}: before 7:00 ET - waiting {wait / 60:.0f} min", flush=True)
            time.sleep(wait)
            prev_watching = None          # the sleep is not a window with no odds calls
            continue
        if tick - last_ref > 300:                                  # every 5 minutes: events + board
            last_ref = tick
            a = board_alerts()
            board_read_ok = a is not None
            if a is not None:
                alerts = a
            events = {}
            for lg, key in SPORT.items():
                try:
                    evs, _ = sm.http_get(f"/sports/{key}/events", {})          # free endpoint
                except Exception as e:
                    print(f"  {lg} events: {type(e).__name__}", flush=True)
                    continue
                for ev in evs or []:
                    cs = tp(ev.get("commence_time"))
                    if cs and now < cs < now + timedelta(hours=36):
                        mk = MARKETS[lg]
                        if any(x.get("market") in mk and board_match(x, ev, lg) and
                               tp(x.get("alerted_utc")) and tp(x["alerted_utc"]) >= now - BOARD_BACK for x in alerts):
                            events[ev["id"]] = (lg, ev)
            events = dict(sorted(events.items(), key=lambda kv: kv[1][1]["commence_time"])[:WATCH_MAX])
            for r in rows:                     # a flagged game is watched to kickoff for its close, past the 20 cap
                st = tp(r.get("start_utc"))
                if st and now < st and r.get("event_id") and r["event_id"] not in events and " @ " in r["game"]:
                    a_, h_ = r["game"].split(" @ ", 1)
                    events[r["event_id"]] = (r["league"], {"id": r["event_id"], "home_team": h_, "away_team": a_,
                                                           "commence_time": r["start_utc"]})
            print(f"  watching {len(events)} games with Board money "
                  f"({', '.join(f'{lg} {sum(1 for v in events.values() if v[0] == lg)}' for lg in SPORT)}); "
                  f"board alerts {len(alerts)}; calls {calls}, credits used {credits}, flags {new}; "
                  f"last 5 min: snapshots {seen['snaps']}, games with Pinnacle AND Hard Rock {len(seen['games_with_both'])}, "
                  f"Pinnacle lines {seen['pin_lines']}, lines both books quote {seen['shared_lines']}", flush=True)
            LAST_WIN.update(pinnacle_lines=seen["pin_lines"], lines_both_books=seen["shared_lines"],
                            games_both_books=len(seen["games_with_both"]))   # Dec 9: into the status file, so an empty
            # Hard Rock feed shows. Dec 10: the window's health - judged against the games watched DURING it.
            if prev_watching is not None:
                blk, deg = window_health(seen, prev_watching, board_read_ok, now)
                ws = window_summary(seen, now)
                doc = window_doc(blk, deg, ws, prev_watching, now)
                LAST_WIN.update(ws, problems=[p["text"] for p in doc["problems"]], paper=[p["text"] for p in doc["paper"]],
                                watched=prev_watching, state=doc["state"])
                print(f"  health: {doc['state']} | evaluations {ws['evaluations']}, odds calls {ws['odds_calls']} "
                      f"({ws['odds_errors']} failed), newest update Pinnacle {ws['pinnacle_newest_update_min']} min / "
                      f"Hard Rock {ws['hardrock_newest_update_min']} min, coverage {ws['coverage']}"
                      + (f" | PROBLEMS: {'; '.join(LAST_WIN['problems'])}" if LAST_WIN["problems"] else "")
                      + (f" | paper capture: {'; '.join(LAST_WIN['paper'])}" if LAST_WIN["paper"] else ""), flush=True)
                # Dec 10 (Peter, decision 3): the lane-health monitor judges BM1 every 5 minutes from THIS window, so it
                # is published each window to the private registry (counts and states only). Alerts are the monitor's.
                try:
                    import registry as _rg
                    _pub = _rg.put_json("health/bm1_window.json", doc, "BM1 window")
                except Exception:
                    _pub = False
                if not _pub:
                    print("  health window NOT published (registry write failed) - the monitor will see it as late",
                          flush=True)
            prev_watching = len(events)
            seen = new_window()
            if time.time() - last_status > 1800:                      # status on main every 30 minutes
                write_status({"watching": len(events), "flags_this_run": new, "calls_this_run": calls,
                              "credits_this_run": credits, "mma_capture": dict(mma), "last_5min": dict(LAST_WIN)})
                git_sync(f"{LANE}: status")
                last_status = time.time()
        for eid, (lg, ev) in list(events.items()):
            mk = "totals,alternate_totals" + (",h2h" if "moneyline" in MARKETS[lg] else "")
            seen["calls"] += 1
            try:
                d, cost = odds_get(f"/sports/{SPORT[lg]}/events/{eid}/odds",
                                   {"bookmakers": f"pinnacle,{HR}", "markets": mk, "oddsFormat": "decimal"})
            except Exception as e:      # type only: the URL carries the key
                seen["errors"] += 1
                print(f"  odds {lg}: {type(e).__name__}", flush=True)
                continue
            calls += 1
            credits += cost or 0
            try:   # Dec 14 (Peter: "Let's fix this"): main feed has no Pinnacle -> same book from OddsPapi pinnacle+30
                import pin_backup
                pin_backup.fill(d, lg, fmt="decimal", alts=True)
            except Exception:
                pass
            try:                                   # Dec 6: keep it - Pinnacle + Hard Rock alternate lines, minute by minute
                import sharp_monitor as _sm
                _sm.archive_snapshot(f"bm1_{SPORT[lg]}_{eid}", iso(now), [d] if d else [])
            except Exception:
                pass
            snap = parse_event(d or {})
            pk, hk_ = set(snap.get("pinnacle") or {}), set(snap.get(HR) or snap.get("hardrockbet") or {})
            seen["snaps"] += 1
            seen["pin_lines"] += len(pk)
            seen["shared_lines"] += len(pk & hk_)
            if pk and hk_:
                seen["games_with_both"].add(eid)
            ev = dict(ev, **{k: d.get(k) for k in ("home_team", "away_team", "commence_time") if d and d.get(k)})
            h = {k[1:]: v for k, v in hist.items() if k[0] == eid}
            try:
                window_note(seen, d, lg, snap, h, now, eid)
            except Exception as e:      # monitoring must never stop the watcher
                print(f"  health note skipped: {type(e).__name__}", flush=True)
            near = []
            found = check(ev, lg, snap, h, alerts, now, played, near, nolag_played)
            for nr in near:                                       # Dec 17: passive paper only - no push, no order
                nolag_played.add(tuple(nr["gd"]))
                with open(NOLAG, "a") as fh:
                    fh.write(json.dumps(nr, sort_keys=True) + "\n")
                git_sync(f"{LANE}: no-HR-lag paper row ({lg} {nr['market']})")
            for k, e in (snap.get("pinnacle") or {}).items():         # history AFTER the check (window excludes now)
                hk = (eid,) + k
                hist.setdefault(hk, []).append((now, e["p"]))
                hist[hk] = [x for x in hist[hk] if x[0] >= now - WIN - timedelta(minutes=5)]
            pin = snap.get("pinnacle") or {}
            for r in rows:                                          # close: last pre-game Pinnacle fair at the line
                if r.get("event_id") == eid and tp(r.get("start_utc")) and now < tp(r["start_utc"]):
                    e = pin.get(rkey(r))
                    if e and e.get("p") is not None:
                        a_, h_ = r["game"].split(" @ ", 1)
                        close[gkey(r)] = {"utc": iso(now), "p_side": round(side_p(e["p"], rkey(r), r["side"], h_), 2)}
                        json.dump(close, open(CLOSE, "w"), indent=1, sort_keys=True)
            for r in nolag_rows + near:                             # Dec 17: the same close capture for paper rows
                if r.get("event_id") == eid and tp(r.get("start_utc")) and now < tp(r["start_utc"]):
                    e = pin.get(rkey(r))
                    if e and e.get("p") is not None:
                        a_, h_ = r["game"].split(" @ ", 1)
                        nclose = load_json(NOLAG_CLOSE)
                        nclose[gkey(r)] = {"utc": iso(now), "p_side": round(side_p(e["p"], rkey(r), r["side"], h_), 2)}
                        json.dump(nclose, open(NOLAG_CLOSE, "w"), indent=1, sort_keys=True)
            nolag_rows += near
            for key, side, row in found:
                rows.append(row)
                played.add(tuple(row["gd"]))
                new += 1
                held = manual_holds()
                try:
                    import positions
                    trk = positions.tracker_positions()
                except Exception:
                    trk = None
                hs = None if (held is None or trk is None) else (hold_status(row, held) or tracker_status(row, trk))
                row["config"] = config_epoch(row["utc"])
                if (lg, row["market"]) in PAUSED:
                    row["status"] = "paused_paper"         # Dec 10 (Peter): paper only - no bot, no push, no cap use
                elif held is None or trk is None:
                    row["status"] = "holds_unreadable"
                elif hs == "same":
                    row["status"] = "held_same_side"
                elif hs == "other":
                    row["status"] = "held_other_side"
                elif BOT:
                    # Dec 6 (Peter): the bot bets it - no alert. Same shared cap; the executor prices it at fair.
                    row["status"] = "cap" if pushes_today(load_rows(), now) >= CAP else "to_bot"
                elif not LIVE:
                    row["status"] = "switch_off"
                elif not playable(row):
                    row["status"] = "below_fair"           # Peter's gate: not playable at Hard Rock, so no alert
                elif pushes_today(load_rows(), now) >= CAP:
                    row["status"] = "cap"
                else:
                    try:
                        push(row)
                        row["status"] = "pushed"
                    except Exception as e:
                        row["status"] = f"push_failed_{type(e).__name__}"
                if LIVE and row["status"] in NOTE:
                    try:
                        push(row, row["status"])     # Dec 7: every flag reaches the phone; the status is unchanged
                        row["noted"] = True
                    except Exception as e:
                        row["noted"] = f"failed_{type(e).__name__}"
                append_row(row)
                print(f"  {LANE} flag: {lg} {row['market']} -> {row['status']}", flush=True)
                git_sync(f"{LANE}: flag recorded ({lg} {row['market']}, {row['status']})")
                import bm1_signal                            # Dec 30 (Peter): the same play at the exchanges' own number
                bm1_signal.record(row, datetime.now(timezone.utc), odds_get, SPORT[lg], wake_bot)
                if row["status"] == "to_bot":
                    wake_executor()
        still = {gkey(r) for r in rows if tp(r.get("start_utc")) and now < tp(r["start_utc"])}
        if open_close - still:
            git_sync(f"{LANE}: close captured")
        open_close = still
        if MMA_CAPTURE:
            try:
                dm, cm = odds_get(f"/sports/{MMA_KEY}/odds", {"bookmakers": f"pinnacle,{HR}", "markets": "h2h",
                                                             "oddsFormat": "decimal"})
                calls += 1
                credits += cm or 0
                mma["calls"] += 1
                mma["events"] = len(dm or [])
                sm.archive_snapshot(f"bm1_{MMA_KEY}", iso(now), dm or [])
            except Exception as e:           # type only: the URL carries the key
                mma["errors"] += 1
                if mma["errors"] <= 3:
                    print(f"  mma capture: {type(e).__name__}", flush=True)
        time.sleep(max(1.0, 60 - (time.time() - tick)))
    git_sync(f"{LANE}: run end (closes)")
    print(f"{LANE}: run done - calls {calls}, credits used {credits}, flags {new}; final window: snapshots "
          f"{seen['snaps']}, games with both books {len(seen['games_with_both'])}, shared lines {seen['shared_lines']}",
          flush=True)
    return True


# ------------------------------------------------------------------ scorecard (separate; never merged into a lane)
def flag_key(r):
    """The executor's derive_key for a BM1 flag row ('NFL|A @ B|total|UNDER' / 'NHL|A @ B|side|Team')."""
    return f"{r['league']}|{r['game']}|{'total' if r['market'] == 'total' else 'side'}|{r['side']}"


def dec_of(american):
    try:
        a = float(american)
    except (TypeError, ValueError):
        return None
    return 1 + (a / 100 if a > 0 else 100 / -a) if a else None


def bot_placements(orders, rows, fills=None):
    """Dec 6 (Peter: the 30-play review counts the bot's BM1 bets too). Every BM1 order in the private registry with a
    FILLED leg, as a placed entry at its after-fee price: a take at the price it filled at, a filled Novig bid at the
    alert number it rested at (Pinnacle's fair). Matched to the flag by the executor's own key. No stakes copied.
    A Novig bid's fill is NOT written back onto its order row - the home runner's read lands in the registry's fills
    store, keyed by venue order id and carrying the client id - so a bid also counts as filled when that store says
    FILLED or PARTIAL for its client id (Dec 6: BM1's 10-minute re-posts make Novig bids its main way in)."""
    filled_cids = {str((v or {}).get("client_id") or k) for k, v in (fills or {}).items()
                   if str((v or {}).get("state") or "").upper() in ("FILLED", "PARTIAL")}
    by_key = {flag_key(r): r for r in rows}
    out = []
    for o in orders or []:
        if str(o.get("source") or "") != "bm1":
            continue
        r = by_key.get(str(o.get("key") or ""))
        if not r:
            continue
        legs = [o.get("live_order") or {}] + [x or {} for x in (o.get("live_more") or [])]
        # Dec 10: a Novig TAKE is filled at the home PC and its fill lands in the fills store under its client id (the
        # order's own id), never on the order row - so before this a Novig take fill (most BM1 bot fills) was not counted
        took = [x for x in legs if float(x.get("filled_stake") or 0) > 0 or str(x.get("order_id") or "") in filled_cids]
        rest = o.get("live_rest") or {}
        if took:
            d, venue = dec_of(o.get("live_px_price_after_fee") or o.get("fill_price_after_fee")), took[0].get("book")
        elif float(rest.get("filled_stake") or 0) > 0 or str(rest.get("order_id") or "") in filled_cids:
            # Dec 7: a bid rests at max(fair, alert) (bm1_bid) - a limit, so a fill is at that price or better
            d, venue = dec_of(o.get("bm1_bid") or o.get("alert_price_after_fee")), rest.get("book")
        else:
            continue                       # nothing filled (yet): not a placed play
        if not d:
            continue
        # Dec 7 (Peter): FAIR OR BETTER apart from BELOW FAIR BUT ALERT OR BETTER - against the fair the bot decided on
        # (as shown, whole cents), else the flag's own fair for rows written before Dec 7
        _fd = dec_of(o.get("bm1_fair")) or r.get("fair_dec")
        tier = o.get("bm1_tier") or (None if not _fd else ("FAIR_OR_BETTER" if d >= _fd - 1e-9 else "ALERT_OR_BETTER"))
        out.append({"action": "placed", "source": "bot", "tier": tier, "gd": r["gd"], "game": r["game"],
                    "bet": r["bet"].split(" (")[0], "line": r.get("line"), "venue": str(venue or "").lower(),
                    "placed_utc": o.get("decided_utc"), "price_shown_dec": round(d, 4), "net_dec": round(d, 4),
                    "fee": 0.0, "fair_dec_at_push": r.get("fair_dec"),
                    "qualifying": (d >= r["fair_dec"]) if r.get("fair_dec") else None,
                    "note": "bot BM1 fill from the executor's registry order (after-fee price)"})
    return out


def merge_bot_placements(rows):
    """Append bot placements not already on file. Registry orders are kept 4 days, so this runs at every grade."""
    try:
        import registry
        d = registry.load()
    except Exception as e:
        print(f"{LANE}: registry unreadable for bot placements ({type(e).__name__})")
        return 0
    if not d:
        return 0
    try:
        have = {gkey(json.loads(x)) for x in open(PLACED) if x.strip()}
    except FileNotFoundError:
        have = set()
    new = [p for p in bot_placements(d.get("orders"), rows, d.get("fills")) if gkey(p) not in have]
    if new:
        with open(PLACED, "a") as fh:
            for p in new:
                fh.write(json.dumps(p, sort_keys=True) + "\n")
    print(f"{LANE}: bot placements added to the scorecard: {len(new)}")
    return len(new)


def grade():
    import sharp_monitor as sm
    rows = load_rows()
    merge_bot_placements(rows)
    try:
        res = json.load(open(RESULTS))
    except Exception:
        res = {}
    now = datetime.now(timezone.utc)
    for r in rows:
        k = "|".join(map(str, r["gd"]))
        if k in res or not tp(r["start_utc"]) or now < tp(r["start_utc"]) + timedelta(hours=4):
            continue
        e = {"game": r["game"], "sport": r["league"], "start": r["start_utc"],
             "kind": "tot" if r["market"] == "total" else "ml",
             "side": ("Over" if r["side"] == "OVER" else "Under") if r["market"] == "total" else r["side"],
             "pt": r["line"] if r["line"] is not None else 0}
        try:
            g = sm.find_game(e)
            s = sm.settle(e, g) if g else None
        except Exception:
            s = None
        if s:
            res[k] = s[0]
    json.dump(res, open(RESULTS, "w"), indent=1, sort_keys=True)
    nres = load_json(NOLAG_RESULTS)                          # Dec 17: the no-HR-lag paper rows, graded the same way
    for r in load_nolag():
        k = "|".join(map(str, r["gd"]))
        if k in nres or not tp(r["start_utc"]) or now < tp(r["start_utc"]) + timedelta(hours=4):
            continue
        e = {"game": r["game"], "sport": r["league"], "start": r["start_utc"],
             "kind": "tot" if r["market"] == "total" else "ml",
             "side": ("Over" if r["side"] == "OVER" else "Under") if r["market"] == "total" else r["side"],
             "pt": r["line"] if r["line"] is not None else 0}
        try:
            g = sm.find_game(e)
            s_ = sm.settle(e, g) if g else None
        except Exception:
            s_ = None
        if s_:
            nres[k] = s_[0]
    if nres:
        json.dump(nres, open(NOLAG_RESULTS, "w"), indent=1, sort_keys=True)

    try:
        close = json.load(open(CLOSE))
    except Exception:
        close = {}
    try:
        acts = {gkey(p): p for p in (json.loads(x) for x in open(PLACED) if x.strip())}
    except FileNotFoundError:
        acts = {}
    placed = {k: a for k, a in acts.items() if a.get("action", "placed") == "placed"}
    passed = {k: a for k, a in acts.items() if a.get("action") == "passed"}

    def cl(x, dec):
        c = close.get(gkey(x))
        return clv(dec, c["p_side"]) if c else None

    def line(xs, label):
        """flags -> pushes -> placed (passed); placed plays: net units at the after-fee price, ROI, CLV + coverage."""
        pu = [x for x in xs if x.get("status") == "pushed"]
        pl = [x for x in xs if gkey(x) in placed]
        np_ = sum(1 for x in pu if gkey(x) in passed)
        st = score([(placed[gkey(x)]["net_dec"], res.get(gkey(x))) for x in pl])
        cs = [c for c in (cl(x, placed[gkey(x)]["net_dec"]) for x in pl) if c is not None]
        print(f"  {label:16s} flags {len(xs):3d} -> pushed {len(pu):3d} -> placed {len(pl):3d} (passed {np_})  {st}  "
              f"economic CLV {(f'{sum(cs) / len(cs):+.1f}%' if cs else '-')} (priced {len(cs)} of {len(pl)})")
        return pl

    print(f"{LANE} SCORECARD (separate; 1u = target net profit; placed plays at the actual after-fee price)")
    pl = line(rows, "ALL")
    for lg in SPORT:
        for mk in MARKETS[lg]:
            line([r for r in rows if r["league"] == lg and r["market"] == mk], f"{lg} {'totals' if mk == 'total' else 'ML'}")
    fl = score([(r["hr_dec"], res.get(gkey(r))) for r in rows])
    print(f"  every flag at its pushed Hard Rock price (signal check): {fl}")
    why = {}
    for a in passed.values():
        why[a.get("reason", "unlogged")] = why.get(a.get("reason", "unlogged"), 0) + 1
    unlog = sum(1 for r in rows if r.get("status") == "pushed" and gkey(r) not in acts)
    print(f"  passes by reason: {why or '-'}; pushes with no placed/passed entry yet: {unlog}")
    fire, mcl = tripwire([cl(x, placed[gkey(x)]["net_dec"]) for x in pl])
    try:
        trip = json.load(open(TRIP))
    except Exception:
        trip = {}
    if fire and not trip.get("sent_utc"):
        n = sum(1 for x in pl if gkey(x) in close)
        try:
            sm.notify(f"{LANE} TRIPWIRE - review early",
                      f"Average economic CLV on {n} priced placed plays is {mcl:+.1f}% (below {TRIP_CLV:+.0f}%). "
                      f"Per the pilot terms: review now. The 30-play ROI warning is separate and unchanged.", red=True)
            json.dump({"sent_utc": iso(now), "priced_placed": n, "avg_clv": round(mcl, 2)}, open(TRIP, "w"))
        except Exception as e:
            print(f"{LANE}: tripwire push failed ({type(e).__name__})")
    print(f"  CLV tripwire (economic CLV): {'FIRED' if fire else 'not fired'} (needs {TRIP_N} priced placed plays, "
          f"avg < {TRIP_CLV:+.0f}%)")
    roi_warning(rows, placed, close, now)
    pricing_split(rows, placed, res, close)
    return res


# ------------------------------------------------------------------ the 30-play ROI WARNING (Peter, Dec 10 12:17 PM)
# "Evaluate ROI after 30 distinct settled BM1 plays, not simply 30 placed plays. Include actual bot fills and confirmed
# manual bets, using actual stakes, payouts and fees. Calculate ROI as net realized profit divided by total settled amount
# risked. Exclude paper NHL totals, unfilled orders and pending bets. Send a one-time warning if ROI is below -10%.
# Include record, net profit/loss, units, ROI and economic CLV. No automatic shutdown. I make that decision."
#   plays     the confirmed placements on file (board_move_placed.jsonl: the bot's registry fills + the manual bets Peter
#             confirmed), one per flag (game + market + direction) however many fills it took. Paper flags never count.
#   money     the tracker's own rows for that play (tracker/state.enc, decrypted inside Actions only): same game, same
#             market and side, same book, the bot's rows for a bot play and his own for a manual one. Stake = actual risk,
#             profit = the book's settled profit (fees included; Novig graded from the final). A row whose stake the
#             tracker ESTIMATED is not an actual stake: that play is left out and counted.
#   settled   every matched row W / L / P with a profit; any open row = pending; no row found = unmatched (counted).
# Nothing here stops, pauses or resizes anything. Dollars go only into the phone warning; the log and the state file
# carry counts.
def _book(x):
    return re.sub(r"[^a-z]", "", str(x or "").lower())


def roi_rows_for(flag, place, bets):
    """The tracker rows that ARE this placed play (pure)."""
    import tracker_build as tb
    venue, bot = _book(place.get("venue")), place.get("source") == "bot"
    st = tp(flag.get("start_utc"))
    out = []
    for b in bets:
        if b.get("dup_of") or _book(b.get("book")) != venue or (b.get("source") == "bot") != bot:
            continue
        if not tb.same_event({"league": flag.get("league"), "game": flag.get("game")}, b)[0]:
            continue
        bs = tp(b.get("game_start") or b.get("start"))
        if st and bs and abs((bs - st).total_seconds()) > 12 * 3600:
            continue
        pb = tb.parse_bet(b.get("bet"), bool(b.get("flip")))
        if not pb:
            continue
        if flag["market"] == "total":
            if pb[0] != "total" or pb[1] != flag["side"]:
                continue
        else:
            if pb[0] != "ml":
                continue
            names = tb.toks(pb[1])
            mine = names & tb.toks(flag["side"])
            if len(pb) > 3 and pb[3]:      # a NO / short side holds the other team
                mine = not mine
            if not mine:
                continue
        out.append(b)
    return out


def roi_review(rows, placed, bets, close):
    """{plays: [...], settled, pending, unmatched, estimated, net, risked, roi, units, W, L, P, clv, clv_n} (pure)."""
    by = {gkey(r): r for r in rows}
    out = {"plays": [], "pending": 0, "unmatched": 0, "estimated": 0}
    for k, a in sorted(placed.items(), key=lambda kv: str((by.get(kv[0]) or {}).get("utc") or "")):
        r = by.get(k)
        if not r or r.get("status") == "paused_paper":
            continue
        got = roi_rows_for(r, a, bets)
        if not got:
            out["unmatched"] += 1
            continue
        if any(", est. stake" in str(b.get("source") or "") for b in got):
            out["estimated"] += 1
            continue
        if any(b.get("result") not in ("W", "L", "P") or b.get("profit") is None for b in got):
            out["pending"] += 1
            continue
        try:
            net, risk = sum(float(b["profit"]) for b in got), sum(float(b.get("stake") or b.get("risk")) for b in got)
        except (TypeError, ValueError):
            out["unmatched"] += 1
            continue
        c = close.get(k)
        out["plays"].append({"key": k, "net": net, "risk": risk,
                             "clv": clv(a.get("net_dec"), c["p_side"]) if c else None})
    p = out["plays"]
    out["settled"] = len(p)
    out["net"], out["risked"] = sum(x["net"] for x in p), sum(x["risk"] for x in p)
    out["roi"] = out["net"] / out["risked"] if out["risked"] else None
    out["units"] = out["net"] / ROI_UNIT
    out["W"], out["L"], out["P"] = (sum(1 for x in p if x["net"] > 0), sum(1 for x in p if x["net"] < 0),
                                    sum(1 for x in p if x["net"] == 0))
    cs = [x["clv"] for x in p if x["clv"] is not None]
    out["clv"], out["clv_n"] = (sum(cs) / len(cs) if cs else None), len(cs)
    return out


def roi_warning_text(rv):
    """(title, body) for the phone. Most important first: the ROI against the -10% line."""
    t = f"{LANE} 30-PLAY ROI WARNING: ROI {100 * rv['roi']:+.1f}% (below {100 * ROI_WARN:.0f}%)"
    clv_txt = f"{rv['clv']:+.2f}%" if rv["clv"] is not None else "n/a"
    body = (f"ROI {100 * rv['roi']:+.1f}% on {rv['settled']} settled plays - below the {100 * ROI_WARN:.0f}% line.\n"
            f"Record {rv['W']}-{rv['L']}-{rv['P']}. Net {'-' if rv['net'] < 0 else '+'}${abs(rv['net']):,.2f} "
            f"({rv['units']:+.2f}u at ${ROI_UNIT:,.0f}) on ${rv['risked']:,.2f} risked.\n"
            f"Economic CLV {clv_txt} "
            f"(priced {rv['clv_n']} of {rv['settled']}).\n"
            f"Your decision - nothing has been paused or changed. BM1 keeps running until you say otherwise.")
    return t, body


def roi_warning(rows, placed, close, now):
    """Evaluate and, once, warn. Counts only in the log and in board_move_roi.json."""
    try:
        st = json.load(open(ROI_STATE))
    except Exception:
        st = {}
    try:
        import tracker_store
        bets = list(((tracker_store.load() or {}).get("bets") or {}).values())
    except Exception as e:
        print(f"  30-play ROI warning: NOT EVALUATED - tracker unreadable ({type(e).__name__})")
        json.dump(dict(st, evaluated_utc=iso(now), state="NOT EVALUATED (tracker unreadable)"), open(ROI_STATE, "w"),
                  indent=1, sort_keys=True)
        return None
    rv = roi_review(rows, placed, bets, close)
    fire = rv["settled"] >= ROI_N and rv["roi"] is not None and rv["roi"] < ROI_WARN
    sent = st.get("sent_utc")
    if fire and not sent:
        try:
            import sharp_monitor as sm
            t, body = roi_warning_text(rv)
            sm.notify(t, body, headline=t, red=True, live=True)
            sent = iso(now)
        except Exception as e:
            print(f"  30-play ROI warning push FAILED ({type(e).__name__})")
    json.dump({"evaluated_utc": iso(now), "settled": rv["settled"], "pending": rv["pending"],
               "unmatched": rv["unmatched"], "estimated_stake": rv["estimated"], "needs": ROI_N,
               "sent_utc": sent, "state": ("WARNED" if sent else "WATCHING")}, open(ROI_STATE, "w"), indent=1,
              sort_keys=True)
    print(f"  30-play ROI warning: {rv['settled']} distinct settled plays of {ROI_N} needed (pending {rv['pending']}, "
          f"not found in the tracker {rv['unmatched']}, estimated stake {rv['estimated']}); "
          f"{'SENT ' + sent if sent else 'not sent'}")
    return rv


def pricing_split(rows, placed, res, close):
    """Dec 7 (Peter): bot fills at FAIR OR BETTER apart from bot fills BELOW FAIR BUT ALERT OR BETTER, manual Hard Rock
    plays apart from both, and EVERY valid signal (unfilled included) at its alert price, so missed plays are measured.
    Each: W-L-P, net units, ROI, economic CLV (the price taken x Pinnacle's no-vig close - 1), market-movement CLV
    (Pinnacle's no-vig at the signal x its close - 1: did the market move our way, whatever price we got), beat-close %,
    and the same for each chronological half. Counts and units only."""
    by = {gkey(r): r for r in rows}

    def stats(items, label):
        """items: [(flag row, decimal taken)] in time order."""
        items = sorted(items, key=lambda x: str(x[0].get("utc") or ""))

        def one(xs):
            ec = [c for c in (clv(d, (close.get(gkey(r)) or {}).get("p_side")) for r, d in xs) if c is not None]
            mm = [c for c in (clv(r.get("fair_dec"), (close.get(gkey(r)) or {}).get("p_side")) for r, d in xs)
                  if c is not None]
            return (f"{score([(d, res.get(gkey(r))) for r, d in xs])}; "
                    f"economic CLV {(f'{sum(ec) / len(ec):+.2f}%' if ec else '-')}, "
                    f"market-movement CLV {(f'{sum(mm) / len(mm):+.2f}%' if mm else '-')}, "
                    f"beat close {(f'{100 * sum(1 for c in ec if c > 0) / len(ec):.0f}%' if ec else '-')} "
                    f"(priced {len(ec)} of {len(xs)})")
        h = len(items) // 2
        print(f"  {label}: {len(items)} plays, {len({r['gd'][0] for r, _ in items})} games")
        print(f"     all          {one(items)}")
        if len(items) >= 2:
            print(f"     first half   {one(items[:h])}")
            print(f"     second half  {one(items[h:])}")

    bot = [(by[k], a["net_dec"]) for k, a in placed.items() if a.get("source") == "bot" and k in by and a.get("net_dec")]
    tier = {k: a.get("tier") for k, a in placed.items() if a.get("source") == "bot"}
    man = [(by[k], a["net_dec"]) for k, a in placed.items() if a.get("source") != "bot" and k in by and a.get("net_dec")]
    print(f"{LANE} PRICING SPLIT (Dec 7: fair or better vs below fair but alert or better; manual apart; all signals)")
    stats([x for x in bot if tier.get(gkey(x[0])) == "FAIR_OR_BETTER"], "BOT FILLS - FAIR OR BETTER")
    stats([x for x in bot if tier.get(gkey(x[0])) == "ALERT_OR_BETTER"], "BOT FILLS - BELOW FAIR, ALERT OR BETTER")
    stats(man, "MANUAL HARD ROCK PLAYS")
    valid = [r for r in rows if r.get("status") in ("to_bot", "pushed", "below_fair", "cap") and r.get("hr_dec")]
    stats([(r, r["hr_dec"]) for r in valid], "EVERY VALID SIGNAL at its alert price (filled or not)")
    # Dec 10 (Peter): NHL totals are paper from v2 - graded here, never mixed into the live signals above
    paper = [r for r in rows if r.get("status") == "paused_paper" and r.get("hr_dec")]
    stats([(r, r["hr_dec"]) for r in paper], "PAPER ONLY - PAUSED MARKETS (NHL totals from Dec 10) at the alert price")
    done = {gkey(x[0]) for x in bot + man}
    stats([(r, r["hr_dec"]) for r in valid if gkey(r) not in done], "SIGNALS NOT PLAYED (missed) at the alert price")


def wake_executor():
    """Run the executor now rather than at its next scheduled pass: the fair price is minutes old at best."""
    r = subprocess.run(["gh", "workflow", "run", "executor-dry-run.yml", "--ref", "main"], capture_output=True, text=True)
    print(f"{LANE}: executor {'woken' if r.returncode == 0 else 'NOT woken (its schedule will pick it up)'}", flush=True)


def wake_bot():
    """The MISPRICE bot's job also bets (or, switched off, announces) BM1's NFL totals: run it now, not at its next pass."""
    r = subprocess.run(["gh", "workflow", "run", "misprice-live.yml", "--ref", "main"], capture_output=True, text=True)
    print(f"{LANE}: bot {'woken' if r.returncode == 0 else 'NOT woken (its schedule will pick it up)'}", flush=True)


def dispatch_next():
    """Keep the watcher running through the day: start the next run before this one ends."""
    r = subprocess.run(["gh", "workflow", "run", "board-move.yml", "--ref", "main"], capture_output=True, text=True)
    print(f"{LANE}: next run {'dispatched' if r.returncode == 0 else 'NOT dispatched (schedule will restart it)'}")


if __name__ == "__main__":
    ph = (os.environ.get("BM_PHASE") or "watch").strip().lower()
    if ph == "grade":
        grade()
        git_sync(f"{LANE}: scorecard graded")
        sys.exit(0)
    grade()
    git_sync(f"{LANE}: scorecard graded")
    mins = float(os.environ.get("BM_MINUTES", "") or "330")
    if run(mins) and mins >= 60:             # a short test run never starts the next one
        dispatch_next()
