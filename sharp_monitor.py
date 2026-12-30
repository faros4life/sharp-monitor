#!/usr/bin/env python3
"""
Sharp line-move monitor.

Polls The Odds API, watches the sharp book (Pinnacle by default), and pushes an
alert to your phone (via ntfy.sh) when the sharp line moves meaningfully AND at
least one retail book still offers the old (better) number. If every retail
book has already moved, no alert is sent -- you only hear about bettable spots.

Standard library only. Configure with environment variables (see README).
"""
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import odds_screen  # Nov 5: odds screen feed (odds_screen.json), every game incl. all CFB, 0 extra credits
import pmus_fee as pf  # Nov 18: single source of truth for Polymarket US fees
import hr_scanner   # Nov 4: Hard Rock EV scanner (paper lane + manual ntfy flag; Muse terms 7:19 AM)

ET = ZoneInfo("America/New_York")
API = "https://api.the-odds-api.com/v4"

# Nov 26, 2026 (Peter): "A rewritten alerts.json must never be treated as proof of fresh data."
# The Odds API quota ran out at 6:00 AM ET and the feed failed 57 runs in a row. Every outside signal
# looked fine: the workflow step was green when it got that far, the file was rewritten each run, and
# a zero-alert morning is indistinguishable from a dead feed unless something records whether the
# UPSTREAM FETCH actually succeeded. FEED carries that, and write_alerts_file() publishes it inside
# alerts.json - the file the monitor already reads - so there is no second publish path to keep alive.
#
# fetch_ok is the load-bearing field: True only when a sports odds call COMPLETED and returned a
# parseable list. events_seen then separates a healthy quiet board (fetched fine, nothing qualified)
# from a feed returning nothing at all.
FEED = {"fetch_ok": False, "sports_due": 0, "sports_polled": 0, "events_seen": 0, "alerts_sent": 0,
        "credits_remaining": None, "quota_exhausted": False, "reason": "no poll attempted this run"}

KEY = os.environ.get("ODDS_API_KEY", "")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")
STATE_FILE = os.environ.get("STATE_FILE", "state.json")
SHARP = os.environ.get("SHARP_BOOK", "") or "pinnacle"
# Books you can actually bet. Sharp book + these must stay <= 10 to cost 1 credit per market.
RETAIL = [b.strip() for b in (os.environ.get("RETAIL_BOOKS", "") or
    "hardrockbet_fl,prophetx,novig,kalshi,polymarket_us"   # Oct 25: Polymarket US only; BetMGM/FanDuel/DraftKings dropped
    # (in NYC: set the GitHub variable RETAIL_BOOKS to hardrockbet_fl,prophetx,novig,kalshi,polymarket_us,betmgm,fanduel,draftkings)
).split(",") if b.strip()]
# Second sharp-leaning book that must agree with the sharp move ("none" to turn off).
# CONFIRM_BOOK may list several, comma separated: a sharp move is confirmed when at least as many of them
# agree as disagree (books with no line are ignored).
_cb = os.environ.get("CONFIRM_BOOK", "") or "betonlineag,matchbook,betfair_ex_eu,smarkets"
CONFIRMS = [] if _cb.strip().lower() == "none" else [b.strip() for b in _cb.split(",") if b.strip()]
CONFIRM = CONFIRMS[0] if CONFIRMS else ""
BOOKS = list(dict.fromkeys([SHARP] + RETAIL + CONFIRMS))
LOG_DAYS = 45   # keep graded alerts this long
LOOKAHEAD_H = float(os.environ.get("LOOKAHEAD_HOURS", "") or "24")
# Dec 9 (Peter: "Yes for all" - show games 48h ahead on the Odds Screen). The feed FETCHES 48h so the screen can show
# tomorrow's lines, but alerts, the Hard Rock scanner and every lane still see only games inside LOOKAHEAD_H (24h):
# Lane 1 blocks only 12-24h as paper, so alerting 24-48h out would quietly ADD live Lane 1 (and HR1) scope.
# The odds call is billed per market, not per game, so the wider window costs credits only on a day when a sport has
# no game in the next 24h but one in the next 48h.
SCREEN_LOOKAHEAD_H = max(LOOKAHEAD_H, float(os.environ.get("SCREEN_LOOKAHEAD_HOURS", "") or "48"))
WINDOW_H = float(os.environ.get("MOVE_WINDOW_HOURS", "") or "2")   # compare against lines seen in this window (catches fast moves)
# Moneyline / run line: your book must beat the new sharp fair price by at least this much (0.02 = 2%).
MIN_EDGE = float(os.environ.get("MIN_EDGE", "") or "0.02")
ACTIVE_START_ET = int(os.environ.get("ACTIVE_START_ET", "") or "9")  # only poll 9am..midnight ET
ACTIVE_END_ET = int(os.environ.get("ACTIVE_END_ET", "") or "24")
# Dec 8 (Peter: Lane 1 24/7, "HR1 alerts held to 6 AM-midnight"): the feed may poll around the clock, but the MANUAL
# Hard Rock pushes (HR1, the Hard Rock edge ping) and the morning recap stay inside MANUAL_START_ET-midnight. Bot plays
# are never held - they need nobody awake.
MANUAL_START_ET = int(os.environ.get("MANUAL_START_ET", "") or "6")


def manual_quiet(n=None):
    """True between midnight and MANUAL_START_ET New York time: no manual Hard Rock push, no recap."""
    return (n or now_utc()).astimezone(ET).hour < MANUAL_START_ET
RESERVE = int(os.environ.get("CREDIT_RESERVE", "") or "15")          # never spend below this
MIN_INTERVAL = float(os.environ.get("MIN_INTERVAL_MIN", "") or "5")  # fastest polling per sport
# Dec 5 (Peter: "Fix"): runs are dispatched every 5 minutes, but last_poll is stamped AFTER each sport's fetch and the
# next run checks a few seconds earlier in its own cycle, so "5 minutes since the last poll" was usually 4m50s and the
# sport was skipped: the measured gap between odds pulls was a median 9.8 minutes (123 polls, Dec 4-5), half the runs
# pulling nothing. A sport is now due when it is within POLL_SLACK_S of its interval. Credit budget unchanged: the
# interval itself still comes from poll_interval_min().
POLL_SLACK_S = float(os.environ.get("POLL_SLACK_S", "") or "60")


def archive_snapshot(key, recv, events, folder="odds_minutes"):
    """Dec 6 (Peter: "If you can use the data for other tests or anything else make sure to take advantage"): the
    minute-by-minute odds this monitor already pays for are written as one gz file per sport per pass, and the
    workflow uploads them as a run artifact (90 days). Prices, lines and update times only - no links. Never fatal."""
    try:
        import gzip
        os.makedirs(folder, exist_ok=True)
        slim = [{"id": e.get("id"), "commence_time": e.get("commence_time"), "home_team": e.get("home_team"),
                 "away_team": e.get("away_team"),
                 "bookmakers": [{"key": b.get("key"), "last_update": b.get("last_update"),
                                 "markets": [{"key": m.get("key"), "last_update": m.get("last_update"),
                                              "outcomes": [{k: o.get(k) for k in ("name", "price", "point") if k in o}
                                                           for o in m.get("outcomes") or []]}
                                             for m in b.get("markets") or []]}
                                for b in e.get("bookmakers") or []]} for e in events or []]
        with gzip.open(os.path.join(folder, f"{key}-{recv.replace(':', '')}.json.gz"), "wt") as fh:
            json.dump({"sport": key, "recv_utc": recv, "events": slim}, fh, separators=(",", ":"))
    except Exception as e:
        print(f"snapshot archive skipped ({type(e).__name__})")


def poll_due(last, interval_min, now=None):
    """True when a sport should be polled this run."""
    return (time.time() if now is None else now) - (last or 0) >= interval_min * 60 - POLL_SLACK_S
ONLY = [s.strip() for s in os.environ.get("SPORTS", "").split(",") if s.strip()]
# College football: "filter" = only push alerts for games with an AP Top 25 team (others are still
# scored silently for comparison), "tag" = push everything but label Top 25 / non-Top 25, "off" = no change.
NCAAF_TOP25 = (os.environ.get("NCAAF_TOP25", "") or "filter").lower()
# Spreads/totals: skip alerts when the best available price is worse than this (e.g. -130). "off" disables.
_mj = (os.environ.get("MAX_JUICE", "") or "-130").strip().lower()
MAX_JUICE = None if _mj in ("off", "none", "0") else float(_mj)
# One-time replay: set RECAP_REPLAY_HOURS (e.g. 36) to re-send a full results recap for the last N hours of alerts.
REPLAY_H = float(os.environ.get("RECAP_REPLAY_HOURS", "") or "0")
# Alerts that fire this close to the start (minutes) are tagged LATE. LATE_MODE: "tag" = push with a LATE label (default),
# "mute" = log and grade them but do not push. Either way early vs late results are compared in the recap.
LATE_MIN = float(os.environ.get("LATE_MINUTES", "") or "60")
LATE_MODE = (os.environ.get("LATE_MODE", "") or "tag").lower()
# Repeat alerts (line kept moving on a bet already alerted): "mute" = log them in alerts.json but don't push (default),
# "send" = push them too.
REPEAT_MODE = (os.environ.get("REPEAT_MODE", "") or "mute").lower()
RANKINGS_URL = "https://site.api.espn.com/apis/site/v2/sports/football/college-football/rankings"
# Oct 25: college basketball uses the same Top 25 rule (AP poll), filtered with the same NCAAF_TOP25 setting
RANKINGS = {"americanfootball_ncaaf": ("top25", RANKINGS_URL),
            "basketball_ncaab": ("top25_ncaab",
                                 "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/rankings")}

SPORTS = {
    "americanfootball_nfl":   dict(label="NFL",   markets=["spreads", "totals"], spread=1.0, total=1.0, keys=[3, 7]),
    "americanfootball_ncaaf": dict(label="NCAAF", markets=["spreads", "totals"], spread=1.0, total=1.0, keys=[3, 7]),
    "basketball_nba":         dict(label="NBA",   markets=["spreads", "totals"], spread=1.0, total=1.5, keys=[]),
    "basketball_wnba":        dict(label="WNBA",  markets=["spreads", "totals"], spread=1.0, total=1.5, keys=[]),
    "basketball_ncaab":       dict(label="NCAAB", markets=["spreads", "totals"], spread=1.0, total=1.5, keys=[]),
    # MLB/NHL "spreads" are run/puck lines: watched by price at a fixed +/-1.5 (rl), never by point moves,
    # because a point flip (+1.5 -> -1.5) just means the favorite changed (the moneyline alert covers that).
    "baseball_mlb":           dict(label="MLB",   markets=["h2h", "spreads", "totals"], ml=0.03, rl=0.03, total=0.5,
                                   no_point_moves=True),
    "icehockey_nhl":          dict(label="NHL",   markets=["h2h", "spreads", "totals"], ml=0.03, rl=0.03, total=0.5,
                                   no_point_moves=True, rl_name="PL"),
}


# ---------------------------------------------------------------- helpers
def now_utc():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# Dec 2 (Muse/Peter, "get the data right"): the HR1 push record lived only as hr1_pushed on rows of a 30-day,
# rebuildable feed, and two state rebuilds (Nov 28 and Nov 29, 11:00 UTC) erased it. This file is written AT PUSH
# TIME, one JSON line per HR1 flag, opened in append mode and never rewritten, so placed-vs-flag can be audited
# exactly. Logging only: nothing reads it to bet. No stakes, no account data - the public feed's own fields.
HR1_PUSH_LOG = "hr1_pushes.jsonl"


def hr1_minimum(bet, price, when=None):
    """Dec 6 (Peter, after 8 of 46 HR1 bets went on at a worse number than the alert, 3-5 -38.5%): the HR1 push leads
    with the MINIMUM, same as BM1 - the alert's exact Hard Rock number and price. Text only; nothing else changes."""
    try:
        px = f"{int(float(price)):+d}"
    except (TypeError, ValueError):
        px = str(price)
    at = f" (alert {when.astimezone(ET):%-I:%M %p} ET)" if when else ""
    return f" | MINIMUM {bet} at {px}{at} - a worse number or a worse price = NO BET", f" | MIN {px}"


def record_hr1_push(row, path=HR1_PUSH_LOG):
    try:
        with open(path, "a") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
        return True
    except Exception as x:
        print(f"HR1 push record NOT written: {type(x).__name__}")
        return False


def parse_iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def fmt_pt(p):
    p = float(p)
    s = f"{p:+.1f}".replace(".0", "")
    return "PK" if p == 0 else s


def fmt_price(a):
    a = int(round(a))
    return f"+{a}" if a > 0 else str(a)


def am_to_prob(a):
    a = float(a)
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


def prob_to_am(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return (100 * (1 - p) / p) if p < 0.5 else (-100 * p / (1 - p))


# Nov 8: three live scans died on the provider's 502 (runs 42386669206, 42399045380, 42406502864,
# all 7 Nov) - one transient gateway error and a whole 5-minute scan is lost. Retry ONLY what is
# genuinely transient. 429 is NOT in this list on purpose: that is rate limit or quota, where a
# retry spends another credit and makes it worse, and nor is any 4xx. Two retries, short backoff,
# because the workflow has a 5-minute cadence to keep.
HTTP_RETRY = (500, 502, 503, 504)
HTTP_TRIES = 3


def http_get(path, params):
    params = dict(params, apiKey=KEY)
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    for attempt in range(HTTP_TRIES):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                body = json.loads(r.read().decode())
                rem = r.headers.get("x-requests-remaining")
                return body, (int(float(rem)) if rem is not None else None)
        except urllib.error.HTTPError as e:
            if e.code not in HTTP_RETRY or attempt == HTTP_TRIES - 1:
                raise
            # path only, never the url: the url carries the API key
            print(f"  http {e.code} on {path} - retry {attempt + 1}/{HTTP_TRIES - 1}", flush=True)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt == HTTP_TRIES - 1:
                raise
            print(f"  {type(e).__name__} on {path} - retry {attempt + 1}/{HTTP_TRIES - 1}", flush=True)
        time.sleep(2 + 3 * attempt)


def tg_mirror(text, html=False):
    """Oct 27 (Peter): every ntfy push is mirrored to Telegram (@sharp_fills_bot) so all alerts land in one place.
    Secrets TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID; missing or failing = silently skipped. ntfy is unchanged and always
    fires first. Nothing is printed to the public log."""
    tok, chat = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip(), (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not tok or not chat:
        return
    # Nov 22 (Peter): colour symbol + bold header on EVERY message. Formatting only. HTML first,
    # symbolled plain text as the fallback - a malformed entity must never cost an alert.
    import paid_data
    if paid_data.telegram_off():   # Dec 21 (Peter: "turn all telegram off") - logged, not sent
        print("TELEGRAM OFF: message not sent")
        return
    import tg_format
    rich, plain = tg_format.decorate(text, body_is_html=html)
    for payload in ({"chat_id": chat, "text": rich[:3500], "parse_mode": "HTML"},
                    {"chat_id": chat, "text": plain[:3500]}):
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
                                         data=json.dumps(payload).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            if bool((json.loads(urllib.request.urlopen(req, timeout=15).read().decode()) or {}).get("ok")):
                return
        except Exception:
            print("telegram mirror failed")


def _esc(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_TG_EMOJI = {"moneybag": "\U0001F4B0", "red_circle": "\U0001F534", "yellow_circle": "\U0001F7E1", "white_check_mark": "\u2705",
             "page_facing_up": "\U0001F4C4", "droplet": "\U0001F4A7", "warning": "\u26A0\uFE0F"}


def _tg_prefix(tags):
    return "".join(_TG_EMOJI.get(t, "") for t in tags)


def listed_start(label, commence):
    """Oct 28 (Muse fix list #1): the odds feed gives NBA/NHL starts as the estimated tip/puck drop, 10 min after the
    listed time (7:40 for a 7:30 game). Use the listed time - what the books and exchanges show - for leads, 'late'
    and resting-bid expiry. Only :10/:40 starts in NBA/NHL are moved; everything else is kept as given."""
    if label not in ("NBA", "NHL") or not commence:
        return commence
    try:
        t = parse_iso(commence)
    except Exception:
        return commence
    if t.minute in (10, 40) and t.second == 0:
        return (t - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return commence


# Oct 30 (Peter): the phone only gets bot orders/fills. Sharp alert pushes go quiet (still logged, sent_to_phone, graded,
# and they still wake the executor); PUSH_SHARP_ALERTS=on brings them back. Recaps are unchanged.
PUSH_SHARP = (os.environ.get("PUSH_SHARP_ALERTS") or "off").strip().lower() == "on"
# Nov 3 (Peter): the phone recap is now REAL PLAYS only (plays_recap.py in the bets-board job). The alert-based daily and
# weekly recaps still run and mark alerts reported, but only push when PUSH_ALERT_RECAP=on.
PUSH_ALERT_RECAP = (os.environ.get("PUSH_ALERT_RECAP") or "off").strip().lower() == "on"
# Nov 11 (Peter): Telegram carries BOT PLAYS ONLY. Signal alerts stay on ntfy. TG_SHARP_ALERTS=on
# puts them back on Telegram as well.
TG_SHARP = (os.environ.get("TG_SHARP_ALERTS") or "off").strip().lower() == "on"
# Dec 4, 2026 (Peter: "do it now", on Muse's B-grade recommendation). The monitor's CONFIDENCE GRADE decides whether a
# sharp alert reaches the phone at all. Grade B earned exactly zero over the Oct 20 - Dec 2 graded era (A +0.033/play
# n1027, B 0.000/play n1062, C -0.104/play n80), so B is paper from here: logged, exported and graded exactly as now,
# but SILENT on every channel - no ntfy push and no Telegram mirror. A is the only grade that reaches the phone.
#
# SCOPE, stated narrowly. This gates the MONITOR's own alert push only.
#   * Bot lanes are untouched: the executor reads alerts.json, not the push, and sends its own LIVE PLAY / FILLED /
#     REFUSED messages. A B-grade play the bot places is still announced by the executor.
#   * HR1 and the Hard Rock mispricing ping are their own registered manual lanes with their own backtests, not
#     monitor-grade pushes, so they are NOT muted here (Muse: "this governs the monitor grades only").
#   * Nothing about eligibility, stake, export or grading changes - this is a notification gate.
PUSH_GRADES = {g for g in (os.environ.get("PUSH_GRADES") or "A").upper().replace(",", "") if g.isalpha()}


def grade_pushes(g):
    """True when a monitor alert of this confidence grade may reach the phone (Peter, Dec 4)."""
    return (g or "") in PUSH_GRADES


def notify(title, body, red=False, yellow=False, extra_tags=(), headline=None, live=False, priority="high"):
    """red = late alert; yellow = an earlier alert already came in on this game (the first alert is the play).
    extra_tags: ntfy emoji tags (Oct 26: white_check_mark = phase-1 candidate, page_facing_up = paper only)."""
    if not NTFY_TOPIC:
        print(f"[dry-run alert] {title}\n{body}\n")
        return
    # Oct 28 (Peter): bold first line on every alert: <game> - <bet with line and price> @ <book> (ntfy Markdown on)
    # Dec 12 (Peter, 11:17 AM "Yes"): HR1 plays push at ntfy "urgent" (max, breaks through Do Not Disturb); all else "high".
    hdr = {"Title": title.encode("ascii", "ignore").decode(), "Priority": priority if priority in ("high", "urgent") else "high",
           "Tags": ",".join(list(extra_tags) + [t for t, on in (("red_circle", red), ("yellow_circle", yellow), ("moneybag", True)) if on])}
    if headline:
        hdr["Markdown"] = "yes"
    req = urllib.request.Request(f"https://ntfy.sh/{NTFY_TOPIC}", data=((f"**{headline}**\n" if headline else "") + body).encode(),
                                 method="POST", headers=hdr)
    urllib.request.urlopen(req, timeout=15).read()
    tags = list(extra_tags) + [t for t, on in (("red_circle", red), ("yellow_circle", yellow), ("moneybag", True)) if on]
    # Nov 11 (Peter: "ONLY LIVE PLAY ALERTS GO TO MY TELEGRAM"). Telegram is now reserved for the
    # BOT's own play and order messages, which the executor sends: [LANE 1]/[BOARD V4]/[R1] LIVE
    # PLAY, FILLED, PARTIAL, NO FILL, REFUSED, ERROR, resting and cancellations.
    #
    # A SIGNAL alert is not a bot play. sharp_monitor fires the instant it sees the move; the
    # executor runs separately every ~10 min and decides on its own (a venue at the number or
    # better, pin_check, live guards, revalidation), so "LIVE" on an alert means "coded phase-1
    # CANDIDATE", never "bet placed". Peter was getting those on Telegram because p1_ok bypasses
    # the PUSH_SHARP mute, and an alert with no bot play behind it is exactly the noise he asked
    # to stop. ntfy is UNCHANGED - every alert still reaches the phone there, and the ntfy STOP/GO
    # brake, the HR manual-bet pings and the recaps are all untouched.
    #
    # TG_SHARP_ALERTS=on restores mirroring for every alert. Nov 12 (Peter): live=True (a phase-1 trigger) mirrors always.
    if TG_SHARP or live:   # Nov 12 (Peter): the trigger for anything that goes live reaches Telegram too, same text
        if headline:
            tg_mirror(f"<b>{_esc(headline)}</b>\n{_esc((_tg_prefix(tags) + ' ' + title).strip())}\n{_esc(body)}", html=True)
        else:
            tg_mirror(f"{_tg_prefix(tags)} {title}\n{body}".strip())


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(st):
    with open(STATE_FILE, "w") as f:
        json.dump(st, f)


# ---------------------------------------------------------------- odds parsing
def _age_s(lu, t):
    """Seconds between a provider last_update and the alert time (epoch). None when either is missing."""
    try:
        return round(t - parse_iso(lu).timestamp()) if (lu and t) else None
    except Exception:
        return None


def book_lines(event):
    """{book: {'spreads': {team: (pt, price)}, 'totals': {'Over': (pt, price)}, 'h2h': {team: price}}}"""
    out = {}
    for bk in event.get("bookmakers", []):
        d = out.setdefault(bk["key"], {})
        for m in bk.get("markets", []):
            mk = m["key"]
            for o in m.get("outcomes", []):
                if mk == "h2h":
                    d.setdefault("h2h", {})[o["name"]] = o["price"]
                elif "point" in o:
                    d.setdefault(mk, {})[o["name"]] = (o["point"], o["price"])
    return out


_LU_MK = {"spr": "spreads", "rl": "spreads", "tot": "totals", "ml": "h2h"}


def quote_lu(event, book, kind):
    """Nov 26 (Peter, live-feed integrity): the provider's own last_update for one book's market on this event, or None.
    Logging only - nothing reads it to decide anything."""
    mk = _LU_MK.get(kind)
    for bk in event.get("bookmakers", []):
        if bk.get("key") == book:
            for m in bk.get("markets", []):
                if m.get("key") == mk:
                    return m.get("last_update") or bk.get("last_update")
            return bk.get("last_update")
    return None


def sharp_values(lines, book=None):
    """Flatten one book's lines (sharp book by default) into comparable values: {mkey: value}."""
    v = {}
    sb = lines.get(book or SHARP, {})
    sp = sb.get("spreads", {})
    for team, (pt, _) in sp.items():
        v[f"spreads|{team}"] = pt
    if len(sp) == 2:  # no-vig price of each side at its current point (used for MLB run lines)
        probs = {t: am_to_prob(pr) for t, (_, pr) in sp.items()}
        tot = sum(probs.values())
        for t, (pt, _) in sp.items():
            v[f"rl|{t}|{pt:g}"] = probs[t] / tot
    if "Over" in sb.get("totals", {}):
        v["totals|Over"] = sb["totals"]["Over"][0]
    h = sb.get("h2h", {})
    if len(h) == 2:  # no-vig win probabilities
        probs = {t: am_to_prob(p) for t, p in h.items()}
        tot = sum(probs.values())
        for t, p in probs.items():
            v[f"h2h|{t}"] = p / tot
    return v


NAMES = {"hardrockbet_fl": "Hard Rock FL", "hardrockbet": "Hard Rock", "prophetx": "ProphetX",
         "novig": "Novig", "kalshi": "Kalshi", "polymarket": "Polymarket (global)", "polymarket_us": "Polymarket US", "betmgm": "BetMGM", "fanduel": "FanDuel", "draftkings": "DraftKings",
         "pinnacle": "Pinnacle", "betonlineag": "BetOnline", "lowvig": "LowVig", "matchbook": "Matchbook", "betfair_ex_eu": "Betfair", "smarkets": "Smarkets"}


def nm(b):
    return NAMES.get(b, b)


def book_prices(offers, label):
    """Nov 17 (Peter): every BETTABLE venue's price for THIS side at alert time, so a signal priced at one book can
    later be judged at the price another book was showing. Best after-fee per book. Logging only - no rule reads it.
    Without this, a Hard Rock-signalled play can never be re-priced on an exchange, which is why the Hard Rock CBB
    cell could not be tested anywhere but Hard Rock."""
    out = {}
    for o in offers or ():
        pt, pr, b = (o if len(o) == 3 else (None, o[0], o[1]))
        if b not in BET_BOOKS or pr is None:
            continue
        try:
            af = round(net(pr, b, label), 1)
        except Exception:
            continue
        cur = out.get(b)
        if cur is None or af > cur["after_fee"]:
            out[b] = {"price": pr, "point": pt, "after_fee": af}
    return out


def also(books, best):
    rest = [nm(b) for b in dict.fromkeys(books) if b != best]
    return f" (also: {', '.join(rest)})" if rest else ""


def edge_ok(price, fair):
    """True when betting `price` beats fair win probability `fair` by at least MIN_EDGE."""
    return fair / am_to_prob(price) - 1 >= MIN_EDGE - 1e-9


def edge_price(fair):
    """Worst American price that still clears MIN_EDGE against `fair`."""
    return prob_to_am(fair / (1 + MIN_EDGE))


# Fees on winnings by book (ProphetX keeps 2% of a win). Every comparison, edge, cap, floor and grade uses the
# after-fee price; the alert text still shows the price on the book's screen. Kalshi/Novig (take fees below)/Hard Rock: no win fee.
WIN_FEE = {"prophetx": float(os.environ.get("PX_FEE", "") or "0.02")}
# Taker fees charged on the buy, per $1 contract = coef x P x (1 - P) (Oct 25: Kalshi + Polymarket US added)
TAKER_FEE = {"kalshi": float(os.environ.get("KALSHI_FEE", "") or "0.07"),
             # Nov 18: this was a literal, kept out of an import because this script runs live every
             # 5 minutes and "a new import is a new way for it to fail". That reasoning was sound and
             # is preserved - pmus_fee imports NOTHING from this repo and nothing beyond the standard
             # library, so it is as safe to import as this literal was to type, and there is now
             # exactly one of it instead of five that drifted. PMUS_FEE still overrides, as before.
             "polymarket_us": float(os.environ.get("PMUS_FEE", "") or pf.taker())}


def _p2am(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return (100 * (1 - p) / p) if p < 0.5 else (-100 * p / (1 - p))


# Nov 6 (Peter, live pricing decision). TWO league/status-dependent schedules, both documented:
#   ProphetX prices NHL on a maker/taker SCALE (0.035 taker), everything else as 2% of winnings.
#   Novig charges 0.06 to TAKE a live or futures straight; pre-game straights are free both sides.
# Both default off, so a caller that passes no league and no live flag gets exactly today's answer.
NOVIG_LIVE_TAKER = 0.06
# Dec 28 (Peter: "Odds screen and bot need to know and my alerts"): since Dec 1 Novig charges 0.03 x p x (1-p) per $1 of
# payout to TAKE a pre-game price. It is inside the wallet debit, never a fee line. Measured from wallet-balance drops against
# our own fills: every plain take Dec 1-28 matches, resting fills paid 0, takes through Nov 30 paid 0.
NOVIG_TAKER = float(os.environ.get("NOVIG_FEE", "") or "0.03")
TAKER_FEE["novig"] = NOVIG_TAKER
# Dec 28 (Peter: "Fix it all"): logged alerts are graded on the fee the venue really charged on that day.
NOVIG_FEE_FROM = 1796083200     # 2026-12-01 00:00 UTC
# ProphetX since Dec 10: 0.025 x p x (1-p) per $1 of payout on EVERY trade, win or lose, NHL included (Peter's Dec 26 NHL
# ticket: $236 at 54.75% paid $2.67). It was 2% of winnings before that.
PX_TAKER = float(os.environ.get("PX_TRADE_FEE", "") or "0.025")
PX_FEE_FROM = 1796919247        # 2026-12-10 16:14:07 UTC, the first trade charged this way (clv_basis.PX_PER_TRADE_FROM)


def novig_net(p):
    """Cost after Novig's take fee, implied probability in and out. A RESTING fill pays no fee: do not use it there."""
    return p + NOVIG_TAKER * p * (1 - p)


def novig_gross(p):
    """The Novig price to look for so that taking it costs `p` after the fee."""
    k = NOVIG_TAKER
    return p if not k else ((1 + k) - math.sqrt((1 + k) ** 2 - 4 * k * p)) / (2 * k)


def _is_nhl(league):
    return str(league or "").strip().upper() in ("NHL", "ICEHOCKEY_NHL")


def _coef(book, league, live):
    """The taker coefficient, or None when this book/league takes the win-fee path instead."""
    if book == "prophetx":
        return PX_TAKER
    if book == "novig" and live:
        return NOVIG_LIVE_TAKER
    return None


def net(price, book, league=None, live=False):
    """American price after the book's fee: ProphetX 2% of winnings (-114 -> about -116, +150 -> +147);
    Kalshi / Polymarket US taker fee added to the contract cost (Kalshi -110 -> about -113).
    ProphetX NHL and a live Novig take use their own documented schedules instead."""
    if price is None:
        return price
    k = _coef(book, league, live)
    if k is None:
        fee = WIN_FEE.get(book, 0)
        if fee:
            w = (100 / abs(price) if price < 0 else price / 100) * (1 - fee)
            return -100 / w if w < 1 else w * 100
        k = TAKER_FEE.get(book, 0)
    if k:
        c = am_to_prob(price)
        return _p2am(c + k * c * (1 - c))
    return price


def net_log(e):
    """net() for a LOGGED alert or its fade side, on the fee in force when it was logged."""
    b, t, price = e.get("book"), e.get("t") or 0, e["price"]
    if b == "novig" and t < NOVIG_FEE_FROM:
        return price
    if b == "prophetx" and t < PX_FEE_FROM and price is not None:
        w = (100 / abs(price) if price < 0 else price / 100) * (1 - WIN_FEE[b])
        return -100 / w if w < 1 else w * 100
    return net(e["price"], e.get("book"))


def gross(price, book, league=None, live=False):
    """Inverse of net(): the price the book must show to equal `price` after its fee."""
    if price is None:
        return price
    k = _coef(book, league, live)
    if k is None:
        fee = WIN_FEE.get(book, 0)
        if fee:
            w = (100 / abs(price) if price < 0 else price / 100) / (1 - fee)
            return -100 / w if w < 1 else w * 100
        k = TAKER_FEE.get(book, 0)
    if k:
        e = am_to_prob(price)   # solve c + k c (1 - c) = e for the screen cost c
        c = ((1 + k) - math.sqrt((1 + k) ** 2 - 4 * k * e)) / (2 * k)
        return _p2am(c)
    return price


def has_fee(book, league=None, live=False):
    return bool(WIN_FEE.get(book) or TAKER_FEE.get(book) or _coef(book, league, live))


def fee_note(price, book, league=None, live=False):
    return (f" [{fmt_price(net(price, book, league, live))} after {nm(book)} fee]"
            if has_fee(book, league, live) else "")


def floor_note(fl, book, league=None, live=False):
    return (f" ({nm(book)}: {fmt_price(gross(fl, book, league, live))} or better on screen)"
            if has_fee(book, league, live) else "")


UNIT = float(os.environ.get("EXEC_UNIT", "") or "200")   # + money: risk UNIT; - money: risk to win UNIT (resets ~Nov 1)


def bet_size(price, book):
    """'Bet: risk $220 to win $200' at the price on the book's screen; ProphetX adds what the win nets after its fee."""
    p = float(price)
    risk, win = (UNIT, UNIT * p / 100) if p > 0 else (UNIT * abs(p) / 100, UNIT)
    s = f"Bet: risk ${risk:,.0f} to win ${win:,.0f}"
    c = am_to_prob(p)
    fee = PX_TAKER * c * (1 - c) * (risk + win) if book == "prophetx" else 0
    return s + (f" (nets ${win - fee:,.0f} after {nm(book)} fee)" if fee else "")


def too_juiced(price):
    """Spread/total price worse than MAX_JUICE (e.g. -150 when the cap is -130)."""
    return MAX_JUICE is not None and price < 0 and price < MAX_JUICE


def crossed_key(old, new, keys):
    lo, hi = sorted((abs(old), abs(new)))
    return any(lo <= k <= hi and lo != hi for k in keys) if keys else False


# ---------------------------------------------------------------- AP Top 25 (college football)
ALIASES = {"ole miss": ["mississippi"], "usc": ["southern california", "southern cal"],
           "miami": ["miami (fl)", "miami fl", "miami florida"], "lsu": ["louisiana state"],
           "smu": ["southern methodist"], "byu": ["brigham young"], "ucf": ["central florida"],
           "tcu": ["texas christian"], "pitt": ["pittsburgh"], "uconn": ["connecticut"],
           # ESPN short names vs the Odds API's full names (grading)
           "app state": ["appalachian state"], "southern miss": ["southern mississippi"], "massachusetts": ["umass"],
           "umass": ["massachusetts"], "the citadel": ["citadel"], "sam houston": ["sam houston state"],
           "ul monroe": ["louisiana monroe", "louisiana-monroe", "ulm"], "louisiana": ["louisiana lafayette", "louisiana-lafayette"],
           "fiu": ["florida international"], "utsa": ["ut san antonio", "texas san antonio"], "nc state": ["north carolina state"],
           "uab": ["alabama birmingham"], "unlv": ["nevada las vegas"]}


def _norm(x):
    # accents and apostrophes off so "San José State", "Hawai'i" and "Montréal" match the plain spellings
    x = "".join(ch for ch in unicodedata.normalize("NFKD", str(x)) if not unicodedata.combining(ch))
    for ch in ("'", "\u2019", "\u02bb", "`"):
        x = x.replace(ch, "")
    return " ".join(x.lower().replace(".", "").replace("&", " and ").split())


def load_top25(st, n, sport_key="americanfootball_ncaaf"):
    """{rank: [name variants]} from ESPN's AP poll, cached once per ET day. None if unavailable."""
    ck, url = RANKINGS[sport_key]
    today = n.astimezone(ET).date().isoformat()
    cache = st.get(ck)
    if cache and cache.get("day") == today:
        return cache.get("teams")
    teams = None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode())
        polls = data.get("rankings", [])
        ap = next((p for p in polls if "ap" in _norm(p.get("name", "")).split()
                   or _norm(p.get("type", "")) == "ap"), polls[0] if polls else None)
        if ap:
            teams = []
            for r_ in ap.get("ranks", []):
                t = r_.get("team", {})
                loc = _norm(t.get("location", "") or t.get("nickname", ""))
                locs = [loc] + ALIASES.get(loc, []) + [_norm(t.get("nickname", "")), _norm(t.get("abbreviation", ""))]
                teams.append({"rank": r_.get("current"), "locs": [x for x in dict.fromkeys(locs) if x],
                              "mascot": _norm(t.get("name", "")), "label": t.get("location") or t.get("nickname", "")})
            teams = teams or None
    except Exception as ex:
        print(f"Top 25 fetch failed ({sport_key}): {ex}")
    if teams is not None or not cache:
        st[ck] = {"day": today if teams is not None else "", "teams": teams}
    return teams if teams is not None else (cache or {}).get("teams")


def top25_rank(team_name, teams):
    """(rank, label) if an Odds API team name ('Georgia Bulldogs') is in the Top 25, else None."""
    full = _norm(team_name)
    for t in teams or []:
        for loc in t["locs"]:
            if full == loc or (full.startswith(loc + " ") and (not t["mascot"] or full.endswith(" " + t["mascot"])
                                                               or full == f"{loc} {t['mascot']}")):
                return t["rank"], t["label"]
    return None


def top25_tag(event, teams):
    """(is_top25, ' [Top 25: #5 Indiana]' / ' [non-Top 25]' / ' [Top 25 n/a]')."""
    if teams is None:
        return True, " [Top 25 n/a]"
    hits = [h for h in (top25_rank(event["away_team"], teams), top25_rank(event["home_team"], teams)) if h]
    if hits:
        return True, " [Top 25: " + ", ".join(f"#{r} {lbl}" for r, lbl in hits) + "]"
    return False, " [non-Top 25]"


# ---------------------------------------------------------------- estimated edge (EV) for spreads/totals
# Approximate chance the final margin (spreads) or total lands exactly on each number, by sport.
# Each half point between the bettor's number and Pinnacle's new number is worth about half that chance.
NFL_MARGIN = {1: .035, 2: .035, 3: .15, 4: .05, 5: .035, 6: .055, 7: .09, 8: .03, 9: .02, 10: .055,
              11: .025, 12: .02, 13: .025, 14: .045, 16: .02, 17: .035, 21: .03}
NCAAF_MARGIN = {1: .03, 2: .03, 3: .08, 4: .035, 6: .035, 7: .06, 10: .045, 14: .045, 17: .03, 21: .03}
NFL_TOTAL_KEYS = {37: .04, 40: .035, 41: .045, 43: .035, 44: .04, 47: .04, 51: .035, 54: .03}


def number_mass(sport, kind, k, line):
    k = int(round(abs(k))) if kind == "spr" else int(round(k))
    if kind == "spr":
        if sport == "NFL":
            return NFL_MARGIN.get(k, .015)
        if sport == "NCAAF":
            return NCAAF_MARGIN.get(k, .025)
        return .03 if k <= 12 else .025          # NBA / NCAAB / WNBA
    if sport in ("NHL", "MLB"):                   # goals/runs: Poisson around the line (MLB fatter tails)
        lam = max(float(line), 0.5)
        pm = math.exp(-lam) * lam ** k / math.factorial(k) if k >= 0 else 0
        return pm * (0.8 if sport == "MLB" else 1.0)
    if sport == "NFL":
        return NFL_TOTAL_KEYS.get(k, .025)
    if sport == "NCAAF":
        return .02
    return .022                                    # basketball totals


def half_point_value(sport, kind, a, b, line):
    """Win-probability gained moving from number a to the better number b (b > a in the bettor's favour)."""
    lo, hi = sorted((a, b))
    v, x = 0.0, lo
    while x < hi - 1e-9:
        nxt = x + 0.5
        k = nxt if abs(nxt - round(nxt)) < 1e-9 else x   # the whole number this half step touches
        v += number_mass(sport, kind, k, line) / 2
        x = nxt
    return v


def ev_pct(p, price):
    """Expected value per 1 unit risked at American `price` with win chance p (pushes counted as half)."""
    dec = 1 + (100 / abs(price) if price < 0 else price / 100)
    return p * (dec - 1) - (1 - p)


# ---------------------------------------------------------------- detection
def detect(event, cfg, lines, base):
    """Compare sharp lines now vs. baseline values; return list of alert dicts."""
    alerts = []
    sb = lines.get(SHARP, {})
    retail = {b: lines[b] for b in RETAIL if b in lines}
    cvs = {b: sharp_values(lines, b) for b in CONFIRMS if b in lines}
    cnames = []
    game = f"{event['away_team']} @ {event['home_team']}"
    start = parse_iso(event["commence_time"]).astimezone(ET).strftime("%a %-I:%M %p ET")

    def agree(key, old, new):
        """Does the confirm book sit on the moved side of the sharp move? yes / no / na (no line)."""
        if not CONFIRMS:
            return "off"
        mid = (old + new) / 2
        yes, no = [], []
        for b, cv in cvs.items():
            c = cv.get(key)
            if c is None:
                continue
            (yes if ((c <= mid + 1e-9) if new < old else (c >= mid - 1e-9)) else no).append(b)
        cnames[:] = yes
        if not yes and not no:
            return "na"
        return "yes" if len(yes) >= len(no) and yes else "no"

    def fade_offer(kind, side, pt):
        """Oct 26 (fade-12-24h paper split): best retail price on the OTHER side at the mirrored number, at alert time."""
        offers = []
        for b, d in retail.items():
            if kind in ("spr", "rl"):
                offers += [(p2, pr, b) for t, (p2, pr) in d.get("spreads", {}).items()
                           if t != side and pt is not None and abs(p2 + pt) < 1e-9]
            elif kind == "tot":
                o = "Under" if side == "Over" else "Over"
                if o in d.get("totals", {}) and abs(d["totals"][o][0] - pt) < 1e-9:
                    offers.append((d["totals"][o][0], d["totals"][o][1], b))
            elif kind == "ml":
                offers += [(None, pr, b) for t, pr in d.get("h2h", {}).items() if t != side]
        if not offers:
            return None
        p2, pr, b = max(offers, key=lambda x: 1 / am_to_prob(net(x[1], x[2], cfg["label"])))
        return {"pt": p2, "price": pr, "book": b}

    def add(kind, side, pt, price, book, new_key, text, why, conf, mag=1.0, nb=1, edge=None, evp=None,
            pin_line=None, conv=None, offers=None):
        nc = len(cnames) if conf == "yes" else 0
        if conf == "no":
            return  # confirm book disagrees: likely noise or stale sharp data
        note = {"yes": f" (confirmed by {', '.join(nm(b) for b in cnames)})", "na": f" ({nm(SHARP)} only)", "off": ""}[conf]
        alerts.append(dict(id=f"{event['id']}|{new_key}", ev=event["id"], game=game, start=start,
                           commence=event["commence_time"], kind=kind, side=side, pt=pt, price=price,
                           book=book, net=round(net(price, book, cfg["label"]), 1), conf=conf, text=text, why=why + note,
                           mag=round(mag, 2), nb=nb, edge=edge, nconf=nc, cby=[nm(b) for b in cnames] if conf == "yes" else [],
                           fade=fade_offer(kind, side, pt),
                           # Nov 5 (Peter): evp is computed by walking Pinnacle's number to this bet's number with
                           # half_point_value, which has no distance guard. Carry BOTH numbers and the distance so the
                           # push, the exports and the audit can all see whether an EV figure is a same-line
                           # comparison or a conversion. conv 0 = same line.
                           pin_line=pin_line, conv=conv, prices=book_prices(offers, cfg["label"]),
                           # Nov 26 (Peter): provider timestamps + receipt time, so quote age is measurable. Log only.
                           q_recv=event.get("_recv"), q_pin_lu=quote_lu(event, SHARP, kind),
                           q_book_lu=quote_lu(event, book, kind),
                           evp=round(100 * (evp if evp is not None else edge), 1) if (evp is not None or edge is not None) else None))

    # Spreads: sharp side = team whose number got worse (money pushed it).
    for team, (new, _) in ({} if cfg.get("no_point_moves") else sb.get("spreads", {})).items():
        old = base.get(f"spreads|{team}")
        if old is None or new >= old:
            continue
        move = old - new
        if move < cfg.get("spread", 99) and not crossed_key(old, new, cfg.get("keys", [])):
            continue
        offers = [(pt, pr, b) for b, d in retail.items()
                  for t, (pt, pr) in d.get("spreads", {}).items() if t == team]
        if not offers:
            continue
        pt, pr, b = max(offers, key=lambda x: (x[0], net(x[1], x[2], cfg["label"])))
        if pt > new and not too_juiced(net(pr, b, cfg["label"])):
            opp = [p2 for t2, (_, p2) in sb["spreads"].items() if t2 != team]
            p0 = (am_to_prob(sb["spreads"][team][1]) / (am_to_prob(sb["spreads"][team][1]) + am_to_prob(opp[0]))) if opp else 0.5
            evp = ev_pct(min(max(p0 + half_point_value(cfg["label"], "spr", new, pt, new), .01), .99), net(pr, b, cfg["label"]))
            add("spr", team, pt, pr, b, f"spr|{team}|{new}",
                f"{team} {fmt_pt(pt)} ({fmt_price(pr)}) at {nm(b)}{fee_note(pr, b)}" + also([x[2] for x in offers if x[0] > new], b),
                f"{nm(SHARP)} moved {fmt_pt(old)} -> {fmt_pt(new)}; bet only at {fmt_pt(new + 0.5)} or better",
                agree(f"spreads|{team}", old, new),
                mag=move / (cfg.get("spread") or 1), nb=len([x for x in offers if x[0] > new]), evp=evp,
                pin_line=new, conv=round(abs(pt - new), 1), offers=offers)

    # Totals
    if "Over" in sb.get("totals", {}):
        new = sb["totals"]["Over"][0]
        old = base.get("totals|Over")
        if old is not None and abs(new - old) >= cfg["total"]:
            side = "Over" if new > old else "Under"
            offers = [(d["totals"][side][0], d["totals"][side][1], b)
                      for b, d in retail.items() if side in d.get("totals", {})]
            if offers:
                if side == "Over":
                    pt, pr, b = min(offers, key=lambda x: (x[0], -net(x[1], x[2], cfg["label"])))
                    ok, thr = pt < new, new - 0.5
                else:
                    pt, pr, b = max(offers, key=lambda x: (x[0], net(x[1], x[2], cfg["label"])))
                    ok, thr = pt > new, new + 0.5
                if ok and not too_juiced(net(pr, b, cfg["label"])):
                    tt = sb["totals"]
                    p0 = (am_to_prob(tt[side][1]) / (am_to_prob(tt["Over"][1]) + am_to_prob(tt["Under"][1]))
                          if "Under" in tt and side in tt else 0.5)
                    evp = ev_pct(min(max(p0 + half_point_value(cfg["label"], "tot", pt, new, new), .01), .99), net(pr, b, cfg["label"]))
                    add("tot", side, pt, pr, b, f"tot|{side}|{new}",
                        f"{side} {pt:g} ({fmt_price(pr)}) at {nm(b)}{fee_note(pr, b)}"
                        + also([x[2] for x in offers if (x[0] < new if side == "Over" else x[0] > new)], b),
                        f"{nm(SHARP)} total moved {old:g} -> {new:g}; bet only at {thr:g} or better",
                        agree("totals|Over", old, new),
                        mag=abs(new - old) / cfg["total"],
                        nb=len([x for x in offers if (x[0] < new if side == "Over" else x[0] > new)]), evp=evp,
                        pin_line=new, conv=round(abs(pt - new), 1), offers=offers)

    # Run lines (MLB) and puck lines (NHL): point usually stays at 1.5, so watch the price at that point.
    # Sharp side = team whose no-vig run-line probability rose at an unchanged point.
    if "rl" in cfg and len(sb.get("spreads", {})) == 2:
        sv = sharp_values({SHARP: sb})
        for team, (pt, _) in sb["spreads"].items():
            k = f"rl|{team}|{pt:g}"
            new, old = sv.get(k), base.get(k)
            if old is None or new - old < cfg["rl"]:
                continue
            offers = [(pr, b) for b, d in retail.items()
                      for t, (p2, pr) in d.get("spreads", {}).items() if t == team and p2 == pt]
            if not offers:
                continue
            pr, b = max(offers, key=lambda x: 1 / am_to_prob(net(x[0], x[1], cfg["label"])))
            if edge_ok(net(pr, b, cfg["label"]), new):
                add("rl", team, pt, pr, b, f"rl|{team}|{pt:g}|{round(new, 2)}",
                    f"{team} {fmt_pt(pt)} {cfg.get('rl_name', 'RL')} {fmt_price(pr)} at {nm(b)}{fee_note(pr, b)}"
                    + also([x[1] for x in offers if edge_ok(net(x[0], x[1], cfg["label"]), new)], b),
                    (f"{nm(SHARP)} {fmt_pt(pt)} fair moved {fmt_price(prob_to_am(old))} -> "
                     f"{fmt_price(prob_to_am(new))}; bet only at {fmt_price(edge_price(new))} or better"
                     + floor_note(edge_price(new), b)),
                    agree(k, old, new),
                    mag=(new - old) / cfg["rl"], nb=len([x for x in offers if edge_ok(net(x[0], x[1], cfg["label"]), new)]),
                    edge=new / am_to_prob(net(pr, b, cfg["label"])) - 1, offers=offers)

    # Moneyline (MLB/NHL): sharp side = team whose no-vig win prob rose.
    if "ml" in cfg and len(sb.get("h2h", {})) == 2:
        sv = sharp_values({SHARP: sb})
        for team in sb["h2h"]:
            new, old = sv.get(f"h2h|{team}"), base.get(f"h2h|{team}")
            if old is None or new - old < cfg["ml"]:
                continue
            offers = [(d["h2h"][team], b) for b, d in retail.items() if team in d.get("h2h", {})]
            if not offers:
                continue
            pr, b = max(offers, key=lambda x: 1 / am_to_prob(net(x[0], x[1], cfg["label"])))
            if edge_ok(net(pr, b, cfg["label"]), new):  # retail price (after any win fee) beats the sharp fair price by MIN_EDGE
                add("ml", team, None, pr, b, f"ml|{team}|{round(new, 2)}",
                    f"{team} ML {fmt_price(pr)} at {nm(b)}{fee_note(pr, b)}"
                    + also([x[1] for x in offers if edge_ok(net(x[0], x[1], cfg["label"]), new)], b),
                    (f"{nm(SHARP)} fair moved {fmt_price(prob_to_am(old))} -> {fmt_price(prob_to_am(new))}; "
                     f"bet only at {fmt_price(edge_price(new))} or better" + floor_note(edge_price(new), b)),
                    agree(f"h2h|{team}", old, new),
                    mag=(new - old) / cfg["ml"], nb=len([x for x in offers if edge_ok(net(x[0], x[1], cfg["label"]), new)]),
                    edge=new / am_to_prob(net(pr, b, cfg["label"])) - 1, offers=offers)
    return alerts


def _alert_iso(commence, lead):
    """The alert time implied by this run's lead (lead = start - now), so phase1 computes lead from alert_utc/start_utc."""
    from datetime import timedelta
    try:
        return (parse_iso(commence) - timedelta(minutes=lead)).isoformat()
    except Exception:
        return None


def phase1_label(a, sport, grade, lead, late, opposite_earlier):
    """Oct 26 (Peter): label each phone alert LANE 1 (candidate for the live filter; Muse's AGREE still decides) or
    PAPER. Same rule as agree_rules.phase1 plus first-side-stays. Labeling only: every alert is still sent and recorded."""
    try:
        import agree_rules
        ok, why = agree_rules.phase1({"book_key": a.get("book"), "book": nm(a.get("book")), "grade": grade, "sport": sport,
                                      "kind": a.get("kind"), "bet": a.get("text") or "",
                                      # Nov 5 (Peter): the Matchbook-only exclusion lives INSIDE phase1 and reads
                                      # confirmed_by. This dict omitted it, so that rule read an empty list and could
                                      # never fire on the phone path, while the executor - which passes the whole
                                      # ledger entry - enforced it. Same function, different inputs. Measured: 3 of
                                      # 629 archived alerts were labelled LIVE that the executor would refuse.
                                      # a["cby"] is set at the detect() site as display names ("Matchbook"), and
                                      # phase1 lowercases before comparing, so it matches. No rule is added or
                                      # changed here; the phone simply now applies the rule that already exists.
                                      "confirmed_by": a.get("cby") or [],
                                      "start_utc": a.get("commence"), "alert_utc": _alert_iso(a.get("commence"), lead),
                                      "late": late}, True)
        why = [w for w in why if w != "no Muse AGREE"]
        if agree_rules.hr_priced({"book_key": a.get("book")}) is not False:   # Oct 27: HR-priced (or unknown) never LIVE
            ok = False
            if not any(w.startswith("Hard Rock") for w in why):
                why = ["Hard Rock-priced: never live" if a.get("book") else "pricing book unknown"] + why
        try:
            paf = round(net(a["price"], a.get("book")))
        except Exception:
            paf = None
        db = agree_rules.deadband({"book_key": a.get("book"), "price_after_fee": paf, "sent_to_phone": True})
        if db is not False:   # Oct 27 retail deadband (or unknown price on a non-ProphetX book): never LIVE
            ok = False
            if not any(w.startswith("retail deadband") for w in why):
                why = [f"retail deadband ({paf} after fee, not ProphetX)" if db else "after-fee price unknown"] + why
        if opposite_earlier:
            ok, why = False, ["opposite side of an earlier alert"] + why
        # Dec 18, 2:20 PM (Peter: "Pause automated Lane 1 NBA Unders immediately. Continue paper tracking."): the
        # executor places nothing for them (executor.L1_NBA_UNDERS_PAPER), so the phone must not call one LIVE either.
        if (str(sport or "").upper() == "NBA" and a.get("kind") == "tot"
                and str(a.get("text") or "").strip().lower().startswith("under")
                and (os.environ.get("EXEC_L1_NBA_UNDERS_PAPER") or "on").strip().lower() != "off"):
            ok, why = False, ["Lane 1 NBA unders paused - paper only (Dec 18)"] + why
        return (ok and not why), why
    except Exception as ex:
        return False, [f"label error {str(ex)[:40]}"]


# ---------------------------------------------------------------- closing-line tracking
def close_value(e, vals):
    """The sharp book's current number for a logged alert's market (None if not comparable)."""
    if e["kind"] == "spr":
        return vals.get(f"spreads|{e['side']}")
    if e["kind"] == "tot":
        return vals.get("totals|Over")
    if e["kind"] == "ml":
        return vals.get(f"h2h|{e['side']}")
    if e["kind"] == "rl":
        return vals.get(f"rl|{e['side']}|{e['pt']:g}")
    return None


def grade(e):
    """CLV vs the sharp closing number: (value, text). Positive = beat the close."""
    c = e.get("close")
    if c is None:
        return None
    if e["kind"] == "spr":
        v = e["pt"] - c
        return v, f"{v:+g} pts"
    if e["kind"] == "tot":
        v = (c - e["pt"]) if e["side"] == "Over" else (e["pt"] - c)
        return v, f"{v:+g} pts"
    v = (c / am_to_prob(net_log(e)) - 1) * 100   # % edge of your after-fee price vs closing fair odds
    return v, f"{v:+.1f}%"


def describe(e):
    if e["kind"] == "spr":
        return f"{e['side']} {fmt_pt(e['pt'])} ({fmt_price(e['price'])})"
    if e["kind"] == "tot":
        return f"{e['side']} {e['pt']:g} ({fmt_price(e['price'])})"
    if e["kind"] == "rl":
        return f"{e['side']} {fmt_pt(e['pt'])} {'PL' if e.get('sport') == 'NHL' else 'RL'} {fmt_price(e['price'])}"
    return f"{e['side']} ML {fmt_price(e['price'])}"


# ---------------------------------------------------------------- timing and confidence grade
def lead_text(m):
    m = max(int(round(m)), 0)
    return f"{m}m" if m < 60 else f"{m // 60}h{m % 60:02d}m"


def sport_rate(st, n, label):
    """(share of this sport's last-30-day alerts that beat the close, sample size)."""
    g = [c for e, c in graded(st, n, 30) if c and e["sport"] == label and not e.get("muted")]
    return (sum(1 for v, _ in g if v > 0) / len(g), len(g)) if g else (None, 0)


def hr_dog(a):
    """Nov 3 (Peter yes, item 34): Hard Rock-priced spread underdogs (points > 0) are not sent: 8-19, -11.9u, lost every week."""
    return a.get("book") in ("hardrockbet", "hardrockbet_fl") and a.get("kind") in ("spr", "rl") and (a.get("pt") or 0) > 0


def confidence(a, st, n, lead_min):
    """0-100 heuristic and an A-D grade. Not a win probability: the recap shows how each grade has actually done.
    25 confirm book agrees (10 if Pinnacle only) + 25 size of the sharp move vs the sport's trigger (caps at 3x)
    + 15 books offering the number (1=5, 2=10, 3+=15) + 15 price (juice only; Nov 3 Peter: edge out) + 15 sport's 30-day
    beat-the-close rate (neutral 50% until 10 samples) + 5 lead time (3h+ = 5, 1h+ = 3, under 1h = 0)."""
    s = {"yes": 25, "na": 10}.get(a.get("conf"), 0)
    s += min(a.get("mag", 1.0), 3.0) / 3.0 * 25
    s += {1: 5, 2: 10}.get(a.get("nb", 1), 15)
    # Nov 3 (Peter yes, item 36): edge ran backwards on W/L, so price points come from the after-fee juice only.
    # Edge is still computed and logged (edge_pct) for the registered edge >= 0 paper slice.
    p = float(net(a["price"], a.get("book")))
    s += 15 if p >= -110 else 10 if p >= -120 else 5 if p >= -130 else 0
    rate, cnt = sport_rate(st, n, a.get("sport") or a.get("label") or "")
    s += (rate if cnt >= 10 else 0.5) * 15
    s += 5 if lead_min >= 180 else 3 if lead_min >= 60 else 0
    s = int(round(min(max(s, 0), 100)))
    return s, ("A" if s >= 75 else "B" if s >= 60 else "C" if s >= 45 else "D")


# ---------------------------------------------------------------- final scores (ESPN, free) and W/L
ESPN_PATH = {"NFL": "football/nfl", "NCAAF": "football/college-football", "NBA": "basketball/nba",
             "WNBA": "basketball/wnba", "NCAAB": "basketball/mens-college-basketball",
             "MLB": "baseball/mlb", "NHL": "hockey/nhl"}
ESPN_EXTRA = {"NCAAF": {"groups": "80"}, "NCAAB": {"groups": "50"}}
ESPN_MORE = {"NCAAF": [{"groups": "81"}]}   # FCS scoreboard too (e.g. The Citadel at Texas A&M)
_SB_CACHE = {}


def espn_scoreboard(sport, day, extra=None):
    """Finished/pending games for one sport on one ET date: [{done, so, away, home}] (cached per run)."""
    key = (sport, day, json.dumps(extra, sort_keys=True) if extra else None)
    if key in _SB_CACHE:
        return _SB_CACHE[key]
    games = []
    try:
        q = {"dates": day.replace("-", ""), "limit": "400"}
        q.update(extra if extra is not None else ESPN_EXTRA.get(sport, {}))
        url = f"https://site.api.espn.com/apis/site/v2/sports/{ESPN_PATH[sport]}/scoreboard?" + urllib.parse.urlencode(q)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode())
        for ev in data.get("events", []):
            comp = (ev.get("competitions") or [{}])[0]
            ty = (comp.get("status") or ev.get("status") or {}).get("type", {})
            g = {"done": bool(ty.get("completed")), "start": ev.get("date"),
                 "so": "so" in str(ty.get("shortDetail", "")).lower().split("/")}
            for c in comp.get("competitors", []):
                t = c.get("team", {})
                names = {_norm(t[k]) for k in ("displayName", "shortDisplayName", "location", "name") if t.get(k)}
                try:
                    pts = int(float(c.get("score")))
                except (TypeError, ValueError):
                    pts = None
                g[c.get("homeAway")] = {"names": names, "loc": _norm(t.get("location", "")), "mascot": _norm(t.get("name", "")),
                                        "abbr": t.get("abbreviation", ""), "pts": pts}
            if "home" in g and "away" in g:
                games.append(g)
    except Exception as ex:
        print(f"Scoreboard fetch failed ({sport} {day}): {ex}")
        return []  # not cached: try again next run
    _SB_CACHE[key] = games
    return games


# Dec 2 (Muse's E2 audit): "Los Angeles C" / "Los Angeles Clippers" matched the LAKERS by the location prefix
# ("los angeles ...") and never the Clippers, whose ESPN location is "LA". Utah @ Clippers U225.5 (Nov 17, final 239)
# was graded W from the next day's Utah @ Lakers game. Grading only; no order path reads this.
_LA_NAMES = {"los angeles c": "la clippers", "los angeles clippers": "la clippers", "los angeles l": "los angeles lakers"}


def team_match(odds_name, side):
    full = _norm(odds_name)
    full = _LA_NAMES.get(full, full)
    if full in side["names"]:
        return True
    for alias in [side["loc"]] + [a for k, v in ALIASES.items() if k == side["loc"] for a in v]:
        if alias and (full == alias or full.startswith(alias + " ")):
            return True
    return any(full == alias for alias in ALIASES.get(full, []) if alias in side["names"])


def mascot_match(odds_name, side):
    """Loose fallback: the odds name ends with ESPN's nickname ('... Mountaineers'). Used only when BOTH teams match."""
    m = side.get("mascot")
    full = _norm(odds_name)
    return bool(m) and (full == m or full.endswith(" " + m))


def find_game(e):
    away, home = e["game"].split(" @ ", 1)
    start = parse_iso(e["start"]).astimezone(ET)
    boards = [None] + ESPN_MORE.get(e["sport"], [])
    for test in (team_match, mascot_match):   # exact names first, nicknames only if no exact match anywhere
        for extra in boards:
            for off in (0, 1):  # late games can be filed under the next ET date
                day = (start + timedelta(days=off)).date().isoformat()
                hits = [g for g in espn_scoreboard(e["sport"], day, extra)
                        if test(away, g["away"]) and test(home, g["home"])]
                if hits and (test is team_match or len(hits) == 1):   # nickname match must be unique
                    return hits[0]
    return None


def settle(e, g):
    """('W'|'L'|'P', 'AWY 27, HME 24') at the alert number, or None if not final yet."""
    a, h = g["away"]["pts"], g["home"]["pts"]
    if not g["done"] or a is None or h is None:
        return None
    away, home = e["game"].split(" @ ", 1)
    if e["kind"] == "tot":
        tot = a + h - (1 if (g["so"] and e["sport"] == "NHL") else 0)  # shootout goal doesn't count toward totals
        d = tot - e["pt"]
        if e["side"] == "Under":
            d = -d
    else:
        mine_home = _norm(e["side"]) == _norm(home)
        my, opp = (h, a) if mine_home else (a, h)
        d = (my - opp) + (e["pt"] if e["kind"] in ("spr", "rl") else 0)
    r = "W" if d > 1e-9 else ("L" if d < -1e-9 else "P")
    return r, f"{g['away']['abbr'] or away} {a}, {g['home']['abbr'] or home} {h}"


def units(e, r):
    """Flat 1 unit risked at the alert price, after the book's fee on winnings (ProphetX win at -110 = +0.89u)."""
    if r == "L":
        return -1.0
    if r == "P":
        return 0.0
    p = float(net_log(e))
    return 100 / abs(p) if p < 0 else p / 100


# ---------------------------------------------------------------- true closing line (Oct 25)
# One Pinnacle-only read per game in the last CLOSE_WINDOW minutes before start (runs at any hour, cheap: 1 credit per
# market per game). Closing value = expected profit per 1u of the play's AFTER-FEE price at Pinnacle's no-vig closing
# win chance at the play's own number (half points between Pinnacle's number and the play's number are priced in).
CLOSE_WINDOW = float(os.environ.get("CLOSE_WINDOW_MIN", "") or "30")      # read when the listed start is 20-30 min away:
CLOSE_MIN_LEAD = float(os.environ.get("CLOSE_MIN_LEAD_MIN", "") or "20")  # feed start times can run 5-10 min late (Oct 25)
LABEL_KEY = {v["label"]: k for k, v in SPORTS.items()}
EXEC_BOOKS = ("novig", "kalshi", "prophetx", "polymarket_us")   # books the executor can place
BET_BOOKS = EXEC_BOOKS + ("hardrockbet", "hardrockbet_fl")      # Nov 17: every venue Peter can bet (book_prices)


def close_prob(e, pin):
    """Pinnacle no-vig closing win chance for the play at its own number, or None.

    Kept as a thin wrapper so the three external callers (nba_totals_model, ev_sightings and the
    monitor itself) are unchanged. The arithmetic lives once, in close_prob_detail - two copies of
    this math is exactly how a reader and a writer come to disagree."""
    d = close_prob_detail(e, pin)
    return None if d is None else d["p"]


def close_prob_detail(e, pin):
    """As close_prob, but it RETURNS what it did instead of discarding it: the Pinnacle line it
    read, our line, the conversion applied in points, and whether the clamp bound the result.

    Nov 10 (Peter): the old function applied half_point_value() when Pinnacle's number differed
    from ours and recorded nothing, so no reading could afterwards be told apart from a true
    same-line close. Every branch and every `return None` below is byte-for-byte the old behaviour;
    test_close_prob_identical.py proves it over 10,231 generated cases with exact float equality.
    """
    k, side, pt, lab = e["kind"], e["side"], e.get("pt"), e.get("sport", "")
    if k == "ml":
        h = pin.get("h2h", {})
        if len(h) != 2 or side not in h:
            return None
        pr = {t: am_to_prob(p) for t, p in h.items()}
        return {"p": pr[side] / sum(pr.values()), "market": "moneyline",
                "pin_line": None, "our_line": None, "conv_pts": None, "clamped": False}
    if k in ("spr", "rl"):
        sp = pin.get("spreads", {})
        if len(sp) != 2 or side not in sp:
            return None
        (ppt, ppr), (_, opr) = sp[side], [v for t, v in sp.items() if t != side][0]
        p = am_to_prob(ppr) / (am_to_prob(ppr) + am_to_prob(opr))
        conv = 0.0
        if abs(ppt - pt) > 1e-9:
            if k == "rl":
                return None   # run/puck line at a different point: not comparable
            v = half_point_value(lab, "spr", ppt, pt, ppt)
            p += v if pt > ppt else -v
            conv = round(abs(pt - ppt), 2)
        raw = p
        p = min(max(p, .01), .99)
        return {"p": p, "market": "spread", "pin_line": ppt, "our_line": pt,
                "conv_pts": conv, "clamped": p != raw}
    if k == "tot":
        tt = pin.get("totals", {})
        if "Over" not in tt or "Under" not in tt:
            return None
        ppt = tt["Over"][0]
        p = am_to_prob(tt[side][1]) / (am_to_prob(tt["Over"][1]) + am_to_prob(tt["Under"][1]))
        conv = 0.0
        if abs(ppt - pt) > 1e-9:
            v = half_point_value(lab, "tot", ppt, pt, ppt)
            better = (pt < ppt) if side == "Over" else (pt > ppt)
            p += v if better else -v
            conv = round(abs(pt - ppt), 2)
        raw = p
        p = min(max(p, .01), .99)
        return {"p": p, "market": "total", "pin_line": ppt, "our_line": pt,
                "conv_pts": conv, "clamped": p != raw}
    return None


def closing_reads(st, n):
    """Take the final Pinnacle read for every logged play whose game starts within CLOSE_WINDOW minutes."""
    due = {}
    for e in st["log"]:
        if e.get("cl") or e.get("sport") not in LABEL_KEY or str(e.get("ev", "")).startswith("R|"):
            continue
        mins = (parse_iso(e["start"]) - n).total_seconds() / 60
        if CLOSE_MIN_LEAD <= mins <= CLOSE_WINDOW or (0 < mins < CLOSE_MIN_LEAD and not e.get("cl")):
            due.setdefault((LABEL_KEY[e["sport"]], e["ev"]), []).append(e)
    done = set()
    for (key, ev), es in due.items():
        if st.get("remaining") is not None and st["remaining"] <= RESERVE:
            # Nov 10 (Peter): this used to `return`, abandoning every remaining event with one log
            # line and no per-play record - and `due` is a dict, so WHICH events had already been
            # read was effectively arbitrary. The coverage gap was real and invisible. Same zero
            # spend, but each unread play now says so on its own row.
            for e in es:
                e["cl_skip"] = "credit reserve reached"
            continue
        mk = sorted({"h2h" if e["kind"] == "ml" else "totals" if e["kind"] == "tot" else "spreads" for e in es})
        try:
            body, rem = http_get(f"/sports/{key}/events/{ev}/odds",
                                 {"bookmakers": SHARP, "markets": ",".join(mk), "oddsFormat": "american"})
        except Exception as ex:
            print(f"Closing read failed {key} {ev}: {str(ex)[:120]}")
            continue
        if rem is not None:
            st["remaining"] = rem
        pin = book_lines(body).get(SHARP, {})
        for e in es:
            d = close_prob_detail(e, pin)
            if d is None:
                e["cl_skip"] = "Pinnacle had no comparable number for this play"
                continue
            p = d["p"]
            ev_close = ev_pct(p, net_log(e))
            # PROVISIONAL by construction: this is a read 20-30 minutes before start, not the
            # close. Measured against the certified historical close it runs 0.61 pt optimistic on
            # average and up to 6.4 pt out on a single play, so conv_pts == 0 here means "same
            # line", never "verified". Only the clv_recover path certifies.
            e["cl"] = {"p": round(p, 4), "ev": round(100 * ev_close, 1),
                       "mins_before": round((parse_iso(e["start"]) - n).total_seconds() / 60),
                       "pin_line": d["pin_line"], "conv_pts": d["conv_pts"],
                       "clamped": d["clamped"], "source": "live read",
                       "read_utc": n.strftime("%Y-%m-%dT%H:%M:%SZ")}
            print(f"Closing read: {describe(e)} {e['game']}: close fair {p:.3f}, value {100 * ev_close:+.1f}%")


def executable(e, sent_text=None):
    """Could the executor have bet this? (alert book or an 'also' book is one it places on)"""
    if e.get("book") in EXEC_BOOKS:
        return True
    t = sent_text or ""
    return any(f"also:" in t and nm(b) in t.split("also:", 1)[1] for b in EXEC_BOOKS)


def settle_pending(st, n):
    """Fill in final score + W/L for alerts whose game should be over (cheap: one scoreboard call per sport/day)."""
    for e in st["log"]:
        if e.get("res") or parse_iso(e["start"]) > n - timedelta(hours=3) or e["sport"] not in ESPN_PATH:
            continue
        g = find_game(e)
        s = settle(e, g) if g else None
        if s:
            e["res"] = {"r": s[0], "score": s[1]}


def graded(st, n, days=None):
    """Started alerts that have a closing number and/or a final result: [(e, clv)] (clv may be None)."""
    out = []
    for e in st["log"]:
        if parse_iso(e["start"]) > n:
            continue
        if days and parse_iso(e["start"]) < n - timedelta(days=days):
            continue
        g = grade(e)
        if g or e.get("res"):
            out.append((e, g))
    return out


ICON = {"W": "\u2705", "L": "\u274c", "P": "\u2796"}


def line_for(e, g):
    res = e.get("res")
    icon = ICON[res["r"]] if res else "\u23f3"
    word = {"W": "WON", "L": "LOST", "P": "PUSH"}[res["r"]] + " " if res else ""
    s = f"{icon} {word}{e['sport']} {describe(e)}: " + (res["score"] if res else "score pending")
    if g:
        s += f" | CLV {g[1]}"
    if e.get("grade"):
        s += f" | {e['grade']}{e['score']}" + (" LATE" if e.get("late") else "")   # Nov 3: edge off the phone
    return s


def record(items):
    w = sum(1 for e, _ in items if e.get("res", {}).get("r") == "W")
    l = sum(1 for e, _ in items if e.get("res", {}).get("r") == "L")
    p = sum(1 for e, _ in items if e.get("res", {}).get("r") == "P")
    u = sum(units(e, e["res"]["r"]) for e, _ in items if e.get("res"))
    return w, l, p, u


def notify_chunks(title, header, lines, footer):
    """ntfy bodies cap near 4 KB: split long recaps into numbered parts instead of dropping alerts."""
    parts, cur = [], []
    size = len(header) + len(footer) + 40
    for ln in lines:
        if size + len(ln) + 1 > 3300 and cur:
            parts.append(cur)
            cur, size = [], 40
        cur.append(ln)
        size += len(ln.encode()) + 1
    parts.append(cur)
    for i, chunk in enumerate(parts, 1):
        body = (header + "\n" if i == 1 else "") + "\n".join(chunk) + (("\n" + footer) if i == len(parts) else "")
        notify(title + (f" ({i}/{len(parts)})" if len(parts) > 1 else ""), body)


UNITS_LABEL = "1u flat at the alert price, after fees"
OLD_CLV = "alert number vs Pinnacle's closing number; it beats it almost by construction, so it is not an edge measure"


def window(items):
    """Actual date window of the plays (ET start dates), e.g. 'Oct 5-25' - replaces '30 days' (Muse, Oct 26)."""
    ds = sorted(parse_iso(e["start"]).astimezone(ET).date() for e, _ in items)
    if not ds:
        return "no plays"
    a, b = ds[0], ds[-1]
    if a == b:
        return a.strftime("%b %-d")
    return f"{a.strftime('%b %-d')}-{b.strftime('%-d') if a.month == b.month else b.strftime('%b %-d')}"


MARKETS = (("overs", lambda e: e["kind"] == "tot" and e["side"] == "Over"),
           ("unders", lambda e: e["kind"] == "tot" and e["side"] == "Under"),
           ("spreads", lambda e: e["kind"] in ("spr", "rl")),
           ("ML", lambda e: e["kind"] == "ml"))


def market_breakdown(items):
    """Peter's layout (Oct 26): per sport overs, unders, spreads (ML last if present), then the all-markets line, best
    to worst. Same units basis as the record."""
    def cell(xs):
        w_, l_, p_, u_ = record(xs)
        return f"{w_}-{l_}" + (f"-{p_}" if p_ else "") + f" {u_:+.2f}u"
    out = []
    for sp in sorted({e["sport"] for e, _ in items}):
        xs = [x for x in items if x[0]["sport"] == sp]
        parts = []
        for lab, f in MARKETS:
            m = [x for x in xs if f(x[0])]
            if m:
                parts.append(f"{lab} {cell(m)}")
            elif lab != "ML":
                parts.append(f"{lab} none")
        w_, l_, p_, u_ = record(xs)
        out.append(f"{sp} ({w_}-{l_}" + (f"-{p_}" if p_ else "") + f", {u_:+.2f}u) - " + " | ".join(parts))
    tot = [(lab, record([x for x in items if f(x[0])])[3]) for lab, f in MARKETS if any(f(x[0]) for x in items)]
    if tot:
        out.append("All markets: " + " | ".join(f"{lab} {v:+.2f}u" for lab, v in sorted(tot, key=lambda t: -t[1])))
    return out


def recap(st, n):
    """Once per ET day: push a recap (W/L, final score, CLV) of every newly settled alert, none dropped.
    Oct 26 (Muse): every block names its universe and window, prints n, one units basis (UNITS_LABEL); the true-close
    block prints n, average AND median, and the as-of time."""
    today = n.astimezone(ET).date().isoformat()
    replay = REPLAY_H > 0 and st.get("replay_done") != f"{today}:{REPLAY_H:g}"
    if st.get("recap_day") == today and not replay:
        return
    st["recap_day"] = today
    if replay:
        st["replay_done"] = f"{today}:{REPLAY_H:g}"
        cutoff = n - timedelta(hours=REPLAY_H)
        allnew = [(e, g) for e, g in graded(st, n) if parse_iso(e["start"]) >= cutoff]
    else:
        allnew = [(e, g) for e, g in graded(st, n) if not e.get("reported")]
    # alerts still waiting on a final score stay unreported until it posts (or 2 days pass)
    for e, _ in allnew:
        if e.get("res") or parse_iso(e["start"]) < n - timedelta(days=2):
            e["reported"] = True
    new = [(e, g) for e, g in allnew if not e.get("muted") and (replay or e.get("reported"))]
    if not new:
        return
    w, l, p, u = record(new)
    clv = [(e, g) for e, g in new if g]
    beat = sum(1 for _, g in clv if g[0] > 0)
    settled = [x for x in new if x[0].get("res")]
    header = "\n".join([f"{'Replay: ' if replay else ''}Record ({window(settled)}, sent only, {UNITS_LABEL}): {w}-{l}"
                        + (f"-{p}" if p else "") + f", {u:+.2f}u" + (f" | line check {beat}/{len(clv)}" if clv else "")]
                       + market_breakdown(settled) + [""])
    lines = [line_for(e, g) for e, g in sorted(new, key=lambda x: x[0]["start"])]
    # ONE universe for every block below: SENT alerts (not muted), settled, whole feed (no "30 days": the window is printed)
    allm = [x for x in graded(st, n) if not x[0].get("muted") and x[0].get("res")]
    month = [x for x in allm if x[0]["sport"] != "NBA"]   # NBA is its own bucket, not part of the system record
    nba = [x for x in allm if x[0]["sport"] == "NBA"]

    def rec_line(label, items):
        w_, l_, p_, u_ = record(items)
        return f"{label} {w_}-{l_}" + (f"-{p_}" if p_ else "") + f" ({u_:+.2f}u, n={len(items)})"

    def chk(items):
        c_ = [x for x in items if x[1]]
        return f"line check {sum(1 for _, g in c_ if g[0] > 0)}/{len(c_)}" if c_ else "line check n/a"
    footer = (f"Units: {UNITS_LABEL}. Every block below = SENT alerts, settled, {window(allm)} (whole feed).\n"
              f"Ex-NBA (system record): {rec_line('', month).strip()}, {chk(month)}")
    if nba:
        footer += f"\nNBA (own bucket): {rec_line('', nba).strip()}, {chk(nba)}"
    cfb = [x for x in graded(st, n) if "t25" in x[0] and x[1]]
    if cfb:
        def split(flag):
            g = [v for e, (v, _) in cfb if e["t25"] is flag]
            return f"{sum(1 for v in g if v > 0)}/{len(g)}"
        footer += (f"\nCollege line check ({window(cfb)}; sent AND not-sent): Top 25 {split(True)}, "
                   f"non-Top 25 {split(False)} (not sent)")
    # grade / timing / confirm / edge: same universe (sent, settled, ex-NBA), restricted to plays that carry the field;
    # the subset size is printed so anyone can reproduce it from alerts.json
    tagged = [x for x in month if x[0].get("grade")]
    if tagged:
        footer += (f"\nBy grade (ex-NBA, graded plays {len(tagged)} of {len(month)}, {window(tagged)}): "
                   + ", ".join(rec_line(gr, [x for x in tagged if x[0]["grade"] == gr])
                               for gr in "ABCD" if any(x[0]["grade"] == gr for x in tagged)))
    timed = [x for x in month if "late" in x[0]]
    if timed:
        footer += (f"\nTiming (ex-NBA, n={len(timed)}): " + rec_line("Early", [x for x in timed if not x[0].get("late")])
                   + " | " + rec_line("Late" + (" (not sent)" if LATE_MODE == "mute" else ""),
                                      [x for x in timed if x[0].get("late")]))
    nba_t = [x for x in nba if x[0].get("grade")]
    if len(nba_t) >= 10:
        footer += (f"\nNBA by grade (graded plays {len(nba_t)} of {len(nba)}): "
                   + ", ".join(rec_line(gr, [x for x in nba_t if x[0]["grade"] == gr])
                               for gr in "ABCD" if any(x[0]["grade"] == gr for x in nba_t)))
    nc_items = [x for x in month if "nconf" in x[0]]
    if nc_items:
        footer += (f"\nBy confirm books (ex-NBA, plays with a confirm count {len(nc_items)} of {len(month)}): " + ", ".join(
            rec_line(f"{lab}", [x for x in nc_items if sel(x[0]["nconf"])])
            for lab, sel in (("0-1", lambda k: k <= 1), ("2", lambda k: k == 2), ("3+", lambda k: k >= 3))
            if any(sel(x[0]["nconf"]) for x in nc_items)))
    ev_items = [x for x in month if x[0].get("evp") is not None]
    if ev_items:
        footer += (f"\nBy edge (ex-NBA, plays with an edge {len(ev_items)} of {len(month)}): " + ", ".join(
            rec_line(lab, [x for x in ev_items if sel(x[0]["evp"])])
            for lab, sel in (("<0%", lambda v: v < 0), ("0-3%", lambda v: 0 <= v < 3), ("3%+", lambda v: v >= 3))
            if any(sel(x[0]["evp"]) for x in ev_items)))
    cl_items = sorted((x[0] for x in allm if x[0].get("cl")), key=lambda e: e["cl"]["ev"])
    if cl_items:
        vals = [e["cl"]["ev"] for e in cl_items]
        beat = sum(1 for v in vals if v > 0)
        mid = vals[len(vals) // 2] if len(vals) % 2 else (vals[len(vals) // 2 - 1] + vals[len(vals) // 2]) / 2
        footer += (f"\nTrue closing value (sent, all sports, n={len(vals)}, as of {n.astimezone(ET).strftime('%b %-d %-I:%M %p ET')}): "
                   f"beat close {beat}/{len(vals)}, avg {sum(vals) / len(vals):+.1f}%, median {mid:+.1f}% per play")
    footer += f"\n(Line check = {OLD_CLV}.)"
    if PUSH_ALERT_RECAP:
        notify_chunks("Sharp recap", header, lines, footer)
    else:
        print("alert recap: phone push off (real plays recap replaces it)")


def weekly_recap(st, n):
    """Mondays (first run after the daily recap): Monday-to-Sunday totals for the week that just ended, in addition to the daily."""
    et = n.astimezone(ET)
    if et.weekday() != 0 or st.get("weekly_day") == et.date().isoformat():
        return
    st["weekly_day"] = et.date().isoformat()
    start = (et - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = et.replace(hour=0, minute=0, second=0, microsecond=0)
    wk_all = [x for x in graded(st, n, 9) if not x[0].get("muted") and start <= parse_iso(x[0]["start"]).astimezone(ET) < end]
    if not wk_all:
        return
    wk = [x for x in wk_all if x[0]["sport"] != "NBA"]       # system record ex-NBA (matches the daily footer)
    wk_nba = [x for x in wk_all if x[0]["sport"] == "NBA"]

    def rl(items):
        w_, l_, p_, u_ = record(items)
        return f"{w_}-{l_}" + (f"-{p_}" if p_ else "") + f" ({u_:+.2f}u)"
    clv = [x for x in wk if x[1]]
    beat = sum(1 for _, g in clv if g[0] > 0)
    pend = sum(1 for e, _ in wk if not e.get("res"))
    lines = [f"Week {start.strftime('%b %-d')} - {(end - timedelta(days=1)).strftime('%b %-d')}, SENT alerts, ex-NBA "
             f"(n={len(wk)}): {rl(wk)} ({UNITS_LABEL})"
             + (f" | line check {beat}/{len(clv)}" if clv else "")
             + (f" | {pend} ungraded" if pend else "")]
    lines.append("By day:")
    for i in range(7):
        d0 = start + timedelta(days=i)
        day = [x for x in wk if parse_iso(x[0]["start"]).astimezone(ET).date() == d0.date()]
        if day:
            lines.append(f"{d0.strftime('%a %b %-d')}: {rl(day)}")
    lines.append("By sport:")
    for sp in sorted({x[0]["sport"] for x in wk}):
        lines.append(f"{sp}: {rl([x for x in wk if x[0]['sport'] == sp])}")
    tagged = [x for x in wk if x[0].get("res") and x[0].get("grade")]
    if tagged:
        lines.append("By grade: " + ", ".join(f"{gr} {rl([x for x in tagged if x[0]['grade'] == gr])}"
                                              for gr in "ABCD" if any(x[0]["grade"] == gr for x in tagged)))
    if wk_nba:
        nclv = [x for x in wk_nba if x[1]]
        lines.append(f"NBA (own bucket): {rl(wk_nba)}" + (f" | {sum(1 for _, g in nclv if g[0] > 0)} of {len(nclv)} beat the close" if nclv else ""))
        nt = [x for x in wk_nba if x[0].get("res") and x[0].get("grade")]
        if len(nt) >= 10:
            lines.append("NBA by grade: " + ", ".join(f"{gr} {rl([x for x in nt if x[0]['grade'] == gr])}"
                                                      for gr in "ABCD" if any(x[0]["grade"] == gr for x in nt)))
    if PUSH_ALERT_RECAP:
        notify("Sharp weekly recap", "\n".join(lines))
    else:
        print("alert weekly recap: phone push off (real plays recap replaces it)")


def floor_line(kind, why):
    """'... bet only at 214 or better' / '... at -7 or better' -> 214.0 / -7.0 (spreads and totals only; None otherwise)."""
    if kind not in ("spr", "tot") or not why:
        return None
    m = re.search(r"bet only at ([+-]?\d+(?:\.\d+)?) or better", why)
    return float(m.group(1)) if m else None


def write_alerts_file(st, n):
    """alerts.json: every alert from the last 45 days (bet, book, price, grade, confirm books, result) for agents/other tools.
    Rewritten each run; the workflow commits it only when it changed."""
    path = os.environ.get("ALERTS_FILE", "") or "alerts.json"
    # Nov 26: last_fetch_ok_utc is the ONLY honest "is the feed alive" signal. It advances only on a
    # fetch that completed; on a failed run it is carried forward from the previous file, so it goes
    # STALE on its own and a monitor can see a 4-hour-old feed behind a green run and a fresh file.
    prev = {}
    try:
        with open(path) as _f:
            prev = (json.load(_f).get("feed_health") or {})
    except Exception:
        prev = {}
    _now = now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")
    health = dict(FEED)
    health["written_utc"] = _now
    health["last_fetch_ok_utc"] = _now if FEED["fetch_ok"] else prev.get("last_fetch_ok_utc")
    # Nov 26, second pass (Peter: "if only one of four sports fetches succeeds, can the feed
    # incorrectly report HEALTHY?"). It could. A hard fetch error propagates and the run dies before
    # this line, which is safe - but the credit-reserve break stops the loop mid-way with fetch_ok
    # already True from the sports that did succeed, and quota_exhausted was not consulted here at
    # all. One sport of four then published HEALTHY and pinged Healthchecks. PARTIAL now outranks
    # HEALTHY, and the ping treats it as not-healthy.
    _short = FEED["sports_polled"] < FEED["sports_due"]
    health["state"] = ("FAILED" if not FEED["fetch_ok"]
                       else "NO_EVENTS" if FEED["events_seen"] == 0
                       else "PARTIAL" if (_short or FEED["quota_exhausted"])
                       else "HEALTHY")   # HEALTHY covers a quiet board: fetched fine, nothing qualified
    if _short and not FEED["reason"]:
        health["reason"] = (f"only {FEED['sports_polled']} of {FEED['sports_due']} due sports "
                            f"were fetched this run")
    out = []
    for e in sorted(st["log"], key=lambda x: x["start"], reverse=True):
        res = e.get("res")
        g = grade(e)
        out.append({
            "start_utc": e["start"], "game": e["game"], "sport": e["sport"], "bet": describe(e),
            "book": nm(e["book"]), "book_key": e["book"], "kind": e["kind"],
            "alert_utc": datetime.fromtimestamp(e["t"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if e.get("t") else None,
            "price": e["price"], "price_after_fee": round(net_log(e)),
            "point": e.get("pt"),
            # Nov 26 (Peter, live-feed integrity): provider timestamps and quote ages at the alert. Logging only.
            "quote_recv_utc": e.get("q_recv"), "quote_pin_utc": e.get("q_pin_lu"), "quote_book_utc": e.get("q_book_lu"),
            "pin_quote_age_s": _age_s(e.get("q_pin_lu"), e.get("t")),
            "book_quote_age_s": _age_s(e.get("q_book_lu"), e.get("t")),
            "grade": e.get("grade"), "score": e.get("score"), "edge_pct": e.get("evp"), "late": bool(e.get("late")),
            "minutes_before_start": e.get("lead"), "confirm": e.get("conf"), "confirmed_by": e.get("cby", []),
            "sent_to_phone": not e.get("muted", False),
            "top25": e.get("t25"), "result": res["r"] if res else None, "final": res["score"] if res else None,
            "beat_close": (g[0] > 0) if g else None, "clv": g[1] if g else None,
            "units_flat": round(units(e, res["r"]), 2) if res else None})
    for row, e in zip(out, sorted(st["log"], key=lambda x: x["start"], reverse=True)):   # Oct 26: fade side (paper split)
        f = e.get("fade")
        res = e.get("res")
        row.update({"fade_book": f["book"] if f else None, "fade_point": f["pt"] if f else None,
                    "fade_price": f["price"] if f else None,
                    "fade_price_after_fee": round(net_log(dict(f, t=e.get("t")))) if f else None,
                    "fade_units": (round(units({"price": f["price"], "book": f["book"], "t": e.get("t")},
                                               {"W": "L", "L": "W", "P": "P"}[res["r"]]), 2)
                                   if (f and res and res["r"] in ("W", "L", "P")) else None)})
    first_text, first_why = {}, {}
    for x in sorted(st.get("sent", []), key=lambda x: x["t"]):
        first_text.setdefault((x["ev"], x["kind"], x["side"]), x.get("text"))
        first_why.setdefault((x["ev"], x["kind"], x["side"]), x.get("why"))
    for row, e in zip(out, sorted(st["log"], key=lambda x: x["start"], reverse=True)):
        cl = e.get("cl") or {}
        row.update({"close_fair_prob": cl.get("p"), "close_value_pct": cl.get("ev"),
                    "beat_true_close": (cl["ev"] > 0) if cl else None, "close_read_mins_before": cl.get("mins_before"),
                    # Nov 10 (Peter): a live feed read is PROVISIONAL even when conv_pts == 0 - a
                    # same-line read 20-30 min out is still not the close. clv_verified is True
                    # ONLY on a certified historical Pinnacle close from the clv_recover path, so
                    # it is False here whenever a reading exists and None where none does. A
                    # historical row has no conversion record at all, and absent evidence stays
                    # absent rather than being backfilled as same-line.
                    "clv_source": ("live read (provisional)" if cl else None),
                    "clv_verified": (False if cl else None),
                    "clv_pin_line": cl.get("pin_line"), "clv_conv_pts": cl.get("conv_pts"),
                    "clv_read_utc": cl.get("read_utc"), "clv_skipped": e.get("cl_skip"),
                    "executable_book": executable(e, first_text.get((e["ev"], e["kind"], e["side"]))),
                    # Nov 17 (Peter, HR1): hr1_pushed = this alert actually reached his phone as an HR1 manual play,
                    # recorded at push time. hr1_eligible = what agree_rules.hr1 says about the stored row now. Keeping
                    # both means an HR1 alert he did NOT bet is still on the record, so "no alert" and "alert, no bet"
                    # can never collapse into one number. Logging only - nothing reads these to place a bet.
                    "hr1_pushed": bool(e.get("hr1")),
                    # Dec 2: only first-trigger HR1 pushes are plays; None = not pushed or pushed before the rule
                    "hr1_first_trigger": e.get("hr1_first_trigger"),
                    # Nov 18 (Peter): the quote-verification verdict and its reason. Without these the gate's
                    # decision lived only in the Actions log, so "blocked, and why" could not be counted from
                    # the record - which is what closing HR1 needs. None = verification never ran for this row
                    # (not eligible, or the row predates the gate). Logging only; nothing reads it to bet.
                    "hr1_verified": e.get("hr1_verified"),
                    "hr1_verify_status": e.get("hr1_verify_status"),
                    "hr1_verify_why": e.get("hr1_verify_why") or None,
                    # Nov 17 (Peter): each bettable venue's own price for this side AT ALERT TIME. Logging only.
                    "prices_at_alert": e.get("prices") or None,
                    # Oct 28 (Muse fix list): global Polymarket is not bettable from the US; tag it so every split can
                    # exclude it. The feed stopped pricing on it Oct 25 (last such alert Oct 26 02:10Z).
                    "pricing_bettable": e.get("book") != "polymarket",
                    # Oct 31 (Muse): the alert's "bet only at X or better" LINE, for spreads/totals - a hard floor for
                    # the executor (no fill at a worse line, whatever the converted price).
                    "floor_line": floor_line(e.get("kind"), first_why.get((e["ev"], e["kind"], e["side"]))),
                    "pin_drop": e.get("pin_drop")})
    try:   # Nov 17: the rule's verdict on the stored row (needs the row's own price_after_fee / top25 / late fields)
        import agree_rules as _ar
        for row in out:
            row["hr1_eligible"] = _ar.hr1(row)[0]
    except Exception as _x:
        print(f"hr1_eligible skipped: {str(_x)[:60]}")
    bets = {(e["ev"], e["kind"], e["side"]): e for e in st["log"]}
    every = []
    for e in sorted(st.get("sent", []), key=lambda x: x["t"], reverse=True):
        b = bets.get((e["ev"], e["kind"], e["side"]), {})
        res = b.get("res")
        every.append({
            "sent_et": datetime.fromtimestamp(e["t"], ET).strftime("%Y-%m-%d %H:%M"), "start_utc": e["start"],
            "game": e["game"], "sport": e["sport"], "bet": describe(e), "book": nm(e["book"]), "price": e["price"],
            "price_after_fee": round(net_log(e)),
            "alert_text": e.get("text"), "why": e.get("why"), "grade": e.get("grade"), "score": e.get("score"),
            "edge_pct": e.get("evp"), "confirmed_by": e.get("cby", []), "late": bool(e.get("late")),
            "minutes_before_start": e.get("lead"), "repeat": e["repeat"], "pushed_to_phone": e["pushed"],
            "bet_result": res["r"] if res else None, "final": res["score"] if res else None})
    try:
        with open(path, "w") as f:
            json.dump({"feed_health": health,
                       "note": ("alerts = one entry per bet (game/market/side), used for the record; result W/L/P or null. "
                                "all_alerts = every alert sent, newest first, repeats marked repeat=true (logged from Oct 21). "
                                "units_flat = 1u risked at the first alert's price, after the book's fee on winnings (ProphetX 2%; price_after_fee). "
                                "Edge, the -130 cap, best-book choice and CLV all use price_after_fee. "
                                "fade_* (from Oct 26) = best retail price on the OTHER side at the mirrored number when the alert fired; fade_units = 1u on that side, after fees. "
                                "close_value_pct = TRUE closing value (from Oct 25): expected profit per 1u of price_after_fee at Pinnacle's "
                                "no-vig win chance from one final read just before start, at the play's own number; beat_true_close = "
                                "close_value_pct > 0. close_value_pct is PROVISIONAL, not certified: it comes from a read 20-30 "
                                "min before start (clv_source, clv_read_utc, close_read_mins_before), and against the certified "
                                "historical Pinnacle close it runs about 0.61 pt optimistic on average, up to 6.4 pt on one play. "
                                "clv_verified is True only for a certified historical close; it is False on every live read, "
                                "including clv_conv_pts == 0, and None where no reading exists. clv_pin_line is Pinnacle's own "
                                "number and clv_conv_pts the half-point conversion applied (0 = our line); both are null on rows "
                                "written before Nov 10, where no conversion record was kept. clv_skipped says why a play has no "
                                "reading. CERTIFIED, MODELED and PROVISIONAL CLV are never combined in one figure. "
                                "The older beat_close/clv fields beat the close almost by construction (ignore). "
                                "executable_book = the alert book or an 'also' book is Novig/Kalshi/ProphetX/Polymarket. pushed_to_phone/sent_to_phone = not muted "
                                "(delivery to the phone is not confirmed)."),
                       "alerts": out, "all_alerts": every}, f, indent=1, sort_keys=True)
    except Exception as ex:
        print(f"alerts file failed: {ex}")


CONF_LABEL = {"yes": "Yes", "na": "Pinnacle only", "off": "-"}


def write_summary(st, n):
    """Table of the last 30 days' alerts (result, score, vs close) on the GitHub run page."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    month = graded(st, n, 30)
    w, l, p, u = record(month)
    clv = [x for x in month if x[1]]
    beat = sum(1 for _, g in clv if g[0] > 0)
    rows = ["| Date | Sport | Bet | Book | Confirmed | Grade | Timing | Result | Score | vs close |", "|---|---|---|---|---|---|---|---|---|---|"]
    for e, g in sorted(month, key=lambda x: x[0]["start"], reverse=True):
        d = parse_iso(e["start"]).astimezone(ET).strftime("%b %-d")
        res = e.get("res")
        c = (ICON["W" if g[0] > 0 else ("P" if g[0] == 0 else "L")] + " " + g[1]) if g else ""
        gr = (f"{e['grade']} {e['score']}" if e.get("grade") else "") + (f" / {e['evp']:+.1f}%" if e.get("evp") is not None else "")
        tm = (("LATE " if e.get("late") else "") + lead_text(e["lead"])) if "lead" in e else ""
        rows.append(f"| {d} | {e['sport']} | {describe(e)} | {nm(e['book'])} | {CONF_LABEL.get(e.get('conf'), '')}{' (' + str(e['nconf']) + ')' if e.get('nconf') else ''} | {gr} | {tm} | "
                    f"{ICON[res['r']] + ' ' + res['r'] if res else ''} | {res['score'] if res else ''} | {c} |")
    pending = sum(1 for e in st["log"] if parse_iso(e["start"]) > n)
    with open(path, "a") as f:
        f.write(f"## Sharp alerts, last 30 days\n\n**Record {w}-{l}-{p} ({u:+.2f}u flat).** "
                f"{beat} of {len(clv)} beat {nm(SHARP)}'s close. {pending} alert(s) waiting for their game to start.\n\n"
                + "\n".join(rows) + "\n")


# ---------------------------------------------------------------- main loop
def poll_interval_min(st, active_sports):
    """Spread the remaining monthly credits across the rest of the month."""
    rem = st.get("remaining")
    if rem is None:
        return 0  # unknown: poll once to learn the balance
    n = now_utc().astimezone(ET)
    nxt = (n.replace(day=28) + timedelta(days=4)).replace(day=1)
    days_left = max((nxt.date() - n.date()).days, 1)
    daily = max(rem - RESERVE, 0) / days_left
    cost = sum(len(SPORTS[s]["markets"]) * math.ceil(len(BOOKS) / 10) for s in active_sports)
    if daily <= 0 or cost == 0:
        return float("inf")
    active_min = (ACTIVE_END_ET - ACTIVE_START_ET) * 60
    return max(MIN_INTERVAL, active_min * cost / daily)


# ---------------------------------------------------------------- state self-heal (Nov 3)
# GitHub evicted the sharp-state cache (Actions cache 10 GB limit) at ~8:10 AM ET Nov 3; the next run started empty and
# alerts.json dropped to 0 bets. If the state ever comes back empty again, rebuild the alert log (bets, results, closing
# reads) and the sent-alert list from the published alerts.json in the checkout. This once: from the last good commit.
RESTORE_SHA = "c4d01d16eeace14170bdfc4e39de8c5a5f955823"
_BOOK_KEY = {v: k for k, v in NAMES.items()}


def _kind_of(bet):
    if re.match(r"^(Over|Under) [0-9.]+ \([+-]?\d+\)$", bet):
        return "tot"
    if re.search(r" ML [+-]?\d+$", bet):
        return "ml"
    if re.search(r" (PL|RL) [+-]?\d+$", bet):
        return "rl"
    return "spr"


def _parse_bet(kind, bet):
    """describe() inverted: (side, point)."""
    if kind == "tot":
        m = re.match(r"^(Over|Under) ([0-9.]+) \(", bet)
        return m.group(1), float(m.group(2))
    if kind == "ml":
        return re.match(r"^(.*) ML [+-]?\d+$", bet).group(1), None
    m = re.match(r"^(.*) ([+-][0-9.]+|PK) (?:\(|PL |RL )", bet)
    return m.group(1), (0.0 if m.group(2) == "PK" else float(m.group(2)))


def _close_from(kind, side, pt, price, book, clv, t=None):
    """grade() inverted: the sharp closing number from the published clv text."""
    try:
        v = float(str(clv).split()[0].rstrip("%"))
    except Exception:
        return None
    if str(clv).endswith("pts"):
        if kind in ("spr", "rl"):
            return round(pt - v, 2)
        return round(pt + v if side == "Over" else pt - v, 2)
    return am_to_prob(net_log({"price": price, "book": book, "t": t})) * (1 + v / 100)


def restore_state(st):
    d, src = None, None
    if not st.get("log"):
        try:
            x = json.load(open(os.environ.get("ALERTS_FILE", "") or "alerts.json"))
            if x.get("alerts"):
                d, src = x, "checkout alerts.json"
        except Exception:
            pass
    if d is None and st.get("restored_from") != RESTORE_SHA:
        try:
            with urllib.request.urlopen("https://raw.githubusercontent.com/faros4life/sharp-monitor/"
                                        f"{RESTORE_SHA}/alerts.json", timeout=30) as r:
                d, src = json.load(r), RESTORE_SHA[:7]
        except Exception as ex:
            print(f"State restore skipped: {str(ex)[:100]}")
            return
    if d is None:
        return
    st["restored_from"] = RESTORE_SHA
    have = {(e["game"], e["start"], e["kind"], e["side"]) for e in st["log"]}
    evs = {}
    for e in st["log"]:
        evs.setdefault(e["game"], []).append((parse_iso(e["start"]), e["ev"]))

    def ev_of(game, start):   # same game within 6 h = same event (listed starts drift between alerts)
        t0 = parse_iso(start)
        m = [v for t1, v in evs.get(game, []) if abs((t1 - t0).total_seconds()) < 6 * 3600]
        if not m:
            m = [f"R|{game}|{start}"]
            evs.setdefault(game, []).append((t0, m[0]))
        return m[0]
    nb = ns = bad = 0
    for a in d.get("alerts") or []:
        try:
            side, _ = _parse_bet(a["kind"], a["bet"])
            if (a["game"], a["start_utc"], a["kind"], side) in have:
                continue
            e = {"id": f"R|{a['game']}|{a['start_utc']}|{a['kind']}|{side}", "ev": ev_of(a["game"], a["start_utc"]),
                 "game": a["game"], "kind": a["kind"], "side": side, "pt": a.get("point"), "price": a["price"],
                 "book": a["book_key"], "conf": a.get("confirm"), "cby": a.get("confirmed_by") or [],
                 "nconf": len(a.get("confirmed_by") or []) if a.get("confirm") == "yes" else 0,
                 "evp": a.get("edge_pct"), "sport": a["sport"], "start": a["start_utc"], "late": bool(a.get("late")),
                 "score": a.get("score"), "grade": a.get("grade"), "restored": True,
                 "fade": ({"book": a["fade_book"], "pt": a.get("fade_point"), "price": a["fade_price"]}
                          if a.get("fade_book") and a.get("fade_price") is not None else None)}
            e["close"] = _close_from(e["kind"], side, e["pt"], e["price"], e["book"], a.get("clv"),
                                     parse_iso(a["alert_utc"]).timestamp() if a.get("alert_utc") else None)
            if a.get("alert_utc"):
                e["t"] = parse_iso(a["alert_utc"]).timestamp()
            if a.get("minutes_before_start") is not None:
                e["lead"] = a["minutes_before_start"]
            if a.get("top25") is not None:
                e["t25"] = a["top25"]
            if not a.get("sent_to_phone", True):
                e["muted"] = True
            # Nov 30: an evicted state cache is rebuilt from alerts.json here, and this projection did not carry
            # the HR1 record, so every rebuild reset hr1_pushed to False (Nov 29 11:00 UTC erased the Stony Brook
            # and Colgate pushes of Nov 28). Logging only; nothing reads these to bet.
            if a.get("hr1_pushed"):
                e.update(hr1=True)
                if a.get("hr1_first_trigger") is not None:
                    e["hr1_first_trigger"] = a["hr1_first_trigger"]   # restored record, not a push (test_hr1 pins the live push's own line)
            for _src, _k in (("hr1_verified", "hr1_verified"), ("hr1_verify_status", "hr1_verify_status"),
                             ("hr1_verify_why", "hr1_verify_why")):
                if a.get(_src) is not None:
                    e[_k] = a[_src]
            if a.get("result"):
                e["res"] = {"r": a["result"], "score": a.get("final")}
            if a.get("close_value_pct") is not None:
                e["cl"] = {"p": a.get("close_fair_prob"), "ev": a["close_value_pct"],
                           "mins_before": a.get("close_read_mins_before")}
            st["log"].append(e)
            nb += 1
        except Exception:
            bad += 1
    sh = {(x["game"], x["start"], int(x.get("t", 0)) // 60) for x in st.setdefault("sent", [])}
    for x in d.get("all_alerts") or []:
        try:
            t = datetime.strptime(x["sent_et"], "%Y-%m-%d %H:%M").replace(tzinfo=ET).timestamp()
            if (x["game"], x["start_utc"], int(t) // 60) in sh:
                continue
            kind = _kind_of(x["bet"])
            side, pt = _parse_bet(kind, x["bet"])
            s = {"ev": ev_of(x["game"], x["start_utc"]), "game": x["game"], "kind": kind, "side": side, "pt": pt,
                 "price": x["price"], "book": _BOOK_KEY.get(x["book"], x["book"]), "sport": x["sport"],
                 "start": x["start_utc"], "t": t, "grade": x.get("grade"), "score": x.get("score"),
                 "evp": x.get("edge_pct"), "cby": x.get("confirmed_by") or [], "late": bool(x.get("late")),
                 "repeat": bool(x.get("repeat")), "pushed": bool(x.get("pushed_to_phone")),
                 "text": x.get("alert_text"), "why": x.get("why"), "restored": True}
            if x.get("minutes_before_start") is not None:
                s["lead"] = x["minutes_before_start"]
            st["sent"].append(s)
            ns += 1
        except Exception:
            bad += 1
    print(f"State restored from {src}: {nb} bets, {ns} sent alerts, {bad} skipped")   # counts only


def run():
    import paid_data
    if paid_data.paid_off():   # Dec 21 (Peter): paid data off on purpose - skip cleanly, no fetch, no failure
        print("PAID DATA OFF (Peter, Dec 21): The Odds API feed skipped - no call made")
        return
    if not KEY:
        sys.exit("Set ODDS_API_KEY")
    st = load_state()
    st.setdefault("hist", {})
    st.setdefault("last_poll", {})
    st.setdefault("alerted", {})
    st.setdefault("log", [])
    restore_state(st)   # Nov 3: self-heal after a cache eviction
    n = now_utc()
    hour_et = n.astimezone(ET).hour
    before_cl = sum(1 for e in st["log"] if e.get("cl"))
    closing_reads(st, n)   # true closing line: final Pinnacle read just before each start (any hour)
    if not (ACTIVE_START_ET <= hour_et < ACTIVE_END_ET):
        # no odds polling overnight, but keep grading finished games (ESPN is free) so late games don't wait till morning
        before = sum(1 for e in st["log"] if e.get("res"))
        settle_pending(st, n)
        if sum(1 for e in st["log"] if e.get("res")) != before or sum(1 for e in st["log"] if e.get("cl")) != before_cl:
            save_state(st)
            write_alerts_file(st, n)
        print("Outside active hours; graded finished games only.")
        return
    settle_pending(st, n)  # final scores + W/L for finished games
    if not manual_quiet(n):   # Dec 8: the feed now polls 24/7; the once-a-day recap still waits for the morning
        recap(st, n)  # once a day: how yesterday's alerts did (W/L, score, closing line)
    if not manual_quiet(n):   # Dec 8: the Monday recap also waits for the morning now that the feed runs 24/7
        weekly_recap(st, n)  # Mondays: last Monday-Sunday totals

    # Free endpoints: which sports are in season, and which have games soon.
    sports, _ = http_get("/sports", {})
    in_season = {s["key"] for s in sports if s.get("active")}
    active = []
    for key in SPORTS:
        if (ONLY and key not in ONLY) or key not in in_season:
            continue
        evs, _ = http_get(f"/sports/{key}/events", {
            "commenceTimeFrom": iso(n), "commenceTimeTo": iso(n + timedelta(hours=SCREEN_LOOKAHEAD_H))})
        if evs:
            active.append(key)
    interval = poll_interval_min(st, active)
    # Nov 9: this printed CONFIRM only - CONFIRMS[0] - so three of the four confirm books never
    # appeared in the log and nobody could see from a run what the confirm set actually was. That
    # is part of why CONFIRM_BOOK went unpassed for so long: the log looked like one book.
    print(f"Books: {SHARP} (sharp)"
          + (f" + {','.join(CONFIRMS)} (confirm, {len(CONFIRMS)})" if CONFIRMS else " + no confirm book")
          + f" vs {RETAIL}  [{len(BOOKS)} books, {math.ceil(len(BOOKS) / 10)} credit(s) per market]")
    print(f"Active sports: {active}; credits left: {st.get('remaining')}; interval: {interval:g} min")

    books = ",".join(BOOKS)
    sent = 0
    HRS = hr_scanner.load()
    top25s = {k: load_top25(st, n, k) for k in RANKINGS if NCAAF_TOP25 != "off" and k in active}
    for key in active:
        if st.get("remaining") is not None and st["remaining"] <= RESERVE:
            print("Credit reserve reached; stopping.")
            FEED["quota_exhausted"] = True          # Nov 26: say it, do not leave it to be inferred
            FEED["credits_remaining"] = st["remaining"]
            FEED["reason"] = f"credit reserve reached ({st['remaining']} left)"
            break
        last = st["last_poll"].get(key, 0)
        if not poll_due(last, interval):
            continue
        FEED["sports_due"] += 1   # due to poll NOW; a sport skipped on its interval is not a miss
        cfg = SPORTS[key]
        events, rem = http_get(f"/sports/{key}/odds", {
            "bookmakers": books, "markets": ",".join(cfg["markets"]), "oddsFormat": "american",
            "includeLinks": "true",   # Nov 5: book deep links for the odds screen (tap a price -> that game on the book)
            "commenceTimeFrom": iso(n), "commenceTimeTo": iso(n + timedelta(hours=SCREEN_LOOKAHEAD_H))})
        # The upstream call returned and parsed. This - not the workflow exiting 0, not the file being
        # rewritten - is what "the feed is alive" means (Nov 26).
        FEED["fetch_ok"] = True
        FEED["sports_polled"] += 1
        FEED["events_seen"] += len(events or [])
        FEED["reason"] = ""
        if rem is not None:
            st["remaining"] = rem
            FEED["credits_remaining"] = rem
        st["last_poll"][key] = time.time()
        _recv = now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")   # Nov 26 (Peter): receipt time of this odds response
        archive_snapshot(key, _recv, events)       # Dec 6: every minute's odds kept for forward research
        for ev in events:
            ev["_recv"] = _recv
            ev["commence_time"] = listed_start(cfg["label"], ev["commence_time"])
            lines = book_lines(ev)
            try:   # Nov 5: odds screen - every game (all CFB, no Top 25 filter), Peter's books + Pinnacle
                _tm = top25s.get(key)
                _rk = [(t, r[0]) for t in (ev["away_team"], ev["home_team"])
                       for r in [top25_rank(t, _tm) if _tm else None] if r]
                odds_screen.add(cfg["label"], ev, lines, _rk, RETAIL, SHARP)
            except Exception as _x:
                print(f"odds screen skipped: {str(_x)[:60]}")
            if parse_iso(ev["commence_time"]) > n + timedelta(hours=LOOKAHEAD_H):
                continue   # Dec 9: a 24-48h game is for the Odds Screen only - no alert, no scanner, no lane
            vals = sharp_values(lines)
            if not vals:
                continue
            try:   # Nov 4: Hard Rock EV scanner on the lines this poll already has (0 extra credits)
                hr_scanner.scan(sys.modules[__name__], ev, cfg, lines,
                                (top25_tag(ev, top25s.get(key))[0] if key in top25s else None), HRS, now_utc())
            except Exception as _x:
                print(f"hr scanner skipped: {str(_x)[:60]}")
            _g = f"{ev['away_team']} @ {ev['home_team']}"
            for e in st["log"] + st.get("sent", []):   # restored entries get their real event id back
                if (str(e.get("ev", "")).startswith("R|") and e["game"] == _g
                        and abs((parse_iso(e["start"]) - parse_iso(ev["commence_time"])).total_seconds()) < 6 * 3600):
                    e["ev"] = ev["id"]
            for e in st["log"]:  # keep each pending alert's closing number current
                if e["ev"] == ev["id"]:
                    c = close_value(e, vals)
                    if c is not None:
                        e["close"] = c
            h = st["hist"].setdefault(ev["id"], {"start": ev["commence_time"], "obs": []})
            cutoff = time.time() - WINDOW_H * 3600
            # Keep readings inside the window; if polls are spaced wider than the window,
            # keep the most recent older reading so there is always something to compare to.
            h["obs"] = [o for o in h["obs"] if o[0] >= cutoff] or h["obs"][-1:]
            if h["obs"]:
                # baseline: earliest value seen in the window for each market key
                base = {}
                for _, v in h["obs"]:
                    for k, x in v.items():
                        base.setdefault(k, x)
                is_t25, tag = (top25_tag(ev, top25s.get(key)) if key in top25s else (None, ""))
                for a in detect(ev, cfg, lines, base):
                    if a["id"] in st["alerted"]:
                        continue
                    lead = (parse_iso(a["commence"]) - now_utc()).total_seconds() / 60
                    late = lead < LATE_MIN
                    a["sport"] = cfg["label"]
                    score, grade = confidence(a, st, n, lead)
                    # repeat = the line kept moving on a bet already alerted (same game/market/side)
                    repeat = any(x["ev"] == a["ev"] and x["kind"] == a["kind"] and x["side"] == a["side"]
                                 for x in st["log"])
                    # earlier alert on this game: the first alert is the play (opposite side = do not bet)
                    mkt = lambda k: "spr" if k in ("spr", "rl") else k
                    prior = sorted((x for x in st["log"] if x["ev"] == a["ev"] and not (x["kind"] == a["kind"] and x["side"] == a["side"])),
                                   key=lambda x: x.get("t", 0))
                    opp = [x for x in prior if mkt(x["kind"]) == mkt(a["kind"])]
                    # HR1 (Peter, 17 Nov): decided HERE, ahead of the mute chain below. It was first written inside
                    # that chain's final `else`, which non-Top-25 college alerts NEVER reach - the chain opens with
                    # `if is_t25 is False and NCAAF_TOP25 == "filter"` and HR1 is non-Top-25 by definition, so every
                    # eligible alert was skipped before the push code ran and hr1_pushed stayed 0 (Fordham Rams
                    # -11.5, 19:35 UTC, the first qualifying alert). It was also unbound on every other branch, which
                    # killed three runs. One assignment, before every use, outside the chain.
                    # MANUAL ONLY: no executor or gate reads agree_rules.hr1; Claude places nothing at Hard Rock.
                    hr1_ok = hr1_sent = False
                    try:
                        import agree_rules as _ar
                        # Nov 24 (Peter): hr1_flag, not hr1. The two flag-only cuts (180-min lead floor,
                        # totals 145-155 dead zone) live there so that hr1() - which also stamps
                        # hr1_eligible on every stored row above - keeps defining the FULL graded pool.
                        # "point" is passed because this dict never carried it: without it the dead zone
                        # would read None on every total and cut nothing while logging as if it had.
                        # Dec 14 (Peter: "yes lets make that hr1"): Pinnacle's total drop that triggered this alert,
                        # in points (mag is the drop in units of the league's total threshold). Kept on the alert row
                        # too, so the tightened rule can be graded forward.
                        if a.get("kind") == "tot":
                            a["pin_drop"] = round((a.get("mag") or 0) * (cfg.get("total") or 0), 2)
                        hr1_ok = (not repeat) and _ar.hr1_flag(
                            {"sport": cfg["label"], "book_key": a.get("book"), "kind": a.get("kind"),
                             "bet": f"{a.get('side')} ", "top25": is_t25, "late": late,
                             "point": a.get("pt"), "pin_drop": a.get("pin_drop"),
                             "price_after_fee": net(a["price"], a["book"], cfg["label"]),
                             # a["start"] is a DISPLAY string ("Tue 7:00 PM ET", line ~582). lead_min cannot parse
                             # it, returned None, and hr1 then failed every alert on "under 60 min before tip" with
                             # no log line - which is why hr1_pushed stayed 0 even after the chain was reordered.
                             # a["commence"] is the ISO game start, the same field write_alerts_file exports.
                             "alert_utc": now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"), "start_utc": a["commence"]})[0]
                    except Exception as _x:
                        print(f"hr1 check skipped: {str(_x)[:60]}")
                    # Dec 15 (Peter: "Ok pause it"): HR1 failed the 2025-26 locked-season check (live >=2.5 rule
                    # -23.2% n55; fluid walk-forward -9.8%/-2.8%). BET NOW pushes stop; the would-flag verdict is kept
                    # on the row so the forward record still grades. HR1_PAUSED=0 restores pushes.
                    if hr1_ok and os.environ.get("HR1_PAUSED", "1") != "0":
                        a["hr1_would_flag"] = True
                        print(f"HR1 PAUSED (not pushed): {a.get('text')} | {a.get('game')}")
                        hr1_ok = False
                    # Nov 18 (Peter): VERIFY THE QUOTE before handing it over as actionable. Eligibility above is
                    # unchanged - this decides only whether the alert is PUSHED, so the record still separates "did
                    # not qualify" from "qualified but could not be verified". Fails safe: anything unreadable,
                    # uncorroborated or implausible is not pushed. Manual only; no executor path reads this.
                    hr1_vst, hr1_vwhy = "verified", ""
                    if hr1_ok:
                        try:
                            import agree_rules as _ar2
                            hr1_vst, hr1_vwhy = _ar2.hr1_quote_status(
                                # the LIVE alert dict carries book_prices() under "prices"; "prices_at_alert" is
                                # only the exported name in write_alerts_file. Reading the export name here would
                                # have returned None on every alert and failed every quote closed - verification
                                # that silently blocks everything is as bad as verification that passes everything.
                                a.get("pt"), net(a["price"], a["book"], cfg["label"]), a.get("prices"))
                        except Exception as _v:
                            hr1_vst, hr1_vwhy = "blocked", f"verification raised {type(_v).__name__}"
                        # Nov 18 (Peter): three states, never two. "blocked" is a SUSPICIOUS quote and is not sent.
                        # "unverified" is a plausible quote that no book corroborates on the exact number - it is
                        # SENT, labelled, because dropping it silently threw away the full-point Hard Rock spreads
                        # HR1 exists to catch (Cincinnati -27.5 against -28.5 elsewhere).
                        a["hr1_verified"] = (hr1_vst == "verified")
                        a["hr1_verify_status"], a["hr1_verify_why"] = hr1_vst, hr1_vwhy
                        if hr1_vst == "blocked":
                            print(f"HR1 NOT PUSHED (suspicious quote): {a['text']} | {a['game']} | {hr1_vwhy}")
                            hr1_ok = False   # eligibility already recorded above; this blocks the push only
                        elif hr1_vst == "unverified":
                            print(f"HR1 PUSHED UNVERIFIED: {a['text']} | {a['game']} | {hr1_vwhy}")
                    # Dec 2 (Peter, "I want HR1 to be the 1st trigger alert when its a play"): an HR1 flag is a PLAY only
                    # when no earlier feed alert sits on the OPPOSITE side of the same game + market. `opp` is built
                    # from st["log"], which holds every first alert - pushed or logged-only - so delivery status of
                    # the earlier alert does not matter. A later trigger is still pushed and logged, labelled PASS,
                    # so that cell keeps grading separately. Manual only; no executor path reads this.
                    hr1_first = not opp
                    # Dec 2, 12:30 (Peter): "i only want to see ones that i need to put in" - a PASS is NOT pushed at
                    # all. It is still written to hr1_pushes.jsonl (sent false, play false) so the later-trigger cell
                    # keeps grading separately.
                    hr1_pass = bool(hr1_ok and not hr1_first)
                    if hr1_pass:
                        print(f"HR1 PASS, not pushed (later trigger, opposite of an earlier alert): {a['text']} | {a['game']}")
                        hr1_ok = False
                    if hr1_ok and manual_quiet():
                        # Dec 8 (Peter): HR1 is placed by hand, so it is held to 6 AM-midnight now that the feed runs
                        # 24/7. Not sent = not a play (Nov 18 rule); written to the HR1 log so the record stays whole.
                        print(f"HR1 held overnight (manual alerts {MANUAL_START_ET} AM-midnight ET): {a['text']} | {a['game']}")
                        record_hr1_push({"source": "night_not_pushed", "alert_utc": iso(now_utc()),
                                         "game": a["game"], "kind": a["kind"], "bet": a["text"].split(" at ")[0],
                                         "hr_line": a.get("pt"), "hr_price": a.get("price"), "pin_line": a.get("pin_line"),
                                         "start_utc": a["commence"], "mins_before_tip": round(lead),
                                         "quote_check": a.get("hr1_verify_status"), "first_trigger": hr1_first,
                                         "play": False, "sent": False})
                        hr1_ok = False
                    prior_note = ""
                    if opp:
                        prior_note = f"\nOPPOSITE of earlier alert {describe(opp[0])} - first alert is the play, don't bet this"
                    elif prior:
                        prior_note = f"\nEarlier alert on this game: {describe(prior[0])} - first alert is the play"
                    if is_t25 is False and NCAAF_TOP25 == "filter" and not hr1_ok:
                        print(f"Skipped (non-Top 25): {a['text']} | {a['game']}")
                    elif late and LATE_MODE == "mute":
                        print(f"Not sent (late, {lead_text(lead)} to start): {a['text']} | {a['game']}")
                    elif repeat and REPEAT_MODE == "mute":
                        print(f"Not sent (repeat): {a['text']} | {a['game']}")
                    elif hr_dog(a):
                        print(f"Not sent (Hard Rock spread dog, Peter Nov 3): {a['text']} | {a['game']}")
                    else:
                        p1_ok, p1_why = phase1_label(a, cfg["label"], grade, lead, late, bool(opp))
                        if p1_ok:   # Oct 26 (Peter): say exactly where to play it
                            _fl = re.search(r"bet only at ([^ ]+(?: [^ ]+)?) or better", a.get("why") or "")
                            label = (f"LIVE - PLAY AT {nm(a['book']).upper()}: {a['text'].split(' at ')[0]}"
                                     + (f", only at {_fl.group(1)} or better" if _fl else "")
                                     + f" | {bet_size(a['price'], a['book'])}")
                        else:
                            label = "PAPER - don't bet (" + "; ".join(p1_why[:2]) + ")"
                        # Nov 3 (Peter yes 8:07 AM): SLOW-HR-EV paper ping - Hard Rock-priced alert whose after-fee price is
                        # >= +2% vs Pinnacle's new no-vig fair. Paper only: check the app's price and the max bet it allows.
                        # Nov 5 ~6:54 AM (Peter, REVERSING the 11:41 UTC bound): "don't limit the pushes, let's see how
                        # many I get and adjust. Show me all HR lag." The conv <= 0.5 push condition is REMOVED - every
                        # conversion distance pushes again, and all six sports flag (hr_scanner.FLAG_LEAGUES). What
                        # STAYS from commit d306dead is the LABELLING: pin_line and conv ride on every alert, and the
                        # push prints Pinnacle's line, the bet's line, and either "same line" or "EV CONVERTED N pt -
                        # treat the % as UNVERIFIED". Volume is COUNTED by league x conversion bucket
                        # (hr_scanner.count_push) so the next adjustment is made on observed numbers, not on argument.
                        # +2% remains the flag's definition, not a limit. Scanner flags still stop inside T-30.
                        hr_ev = (a.get("book") in ("hardrockbet", "hardrockbet_fl") and a.get("evp") is not None
                                 and a["evp"] >= 2.0 and not p1_ok
                                 and cfg["label"] in hr_scanner.FLAG_LEAGUES)
                        if hr_ev and manual_quiet():   # Dec 8: a manual Hard Rock ping, held to 6 AM-midnight
                            hr_ev = False
                            print("HR edge ping held overnight (manual Hard Rock alerts 6 AM-midnight ET)")
                        if hr_ev and not hr_scanner.FLAG:   # Dec 14 (Peter: "HR edge off"; 33-48, -17.5% ROI): no HR edge ping
                            hr_ev = False
                            print("HR edge ping off (Peter, Dec 14) - logged only")
                        if hr_ev:   # Nov 4 9:09 (Peter "fix double ping"): one Hard Rock ping per game / market / side
                            _hk = f"{a.get('ev')}|{'totals' if a.get('kind') == 'tot' else 'spreads'}|{a.get('side')}"
                            if hr_scanner.pinged(HRS, _hk):
                                hr_ev = False
                                print("HR ping skipped: the scanner already pinged this bet")
                            else:
                                hr_scanner.mark(HRS, _hk)
                        if hr_ev:
                            # Nov 3 (Peter 1:51 PM): Hard Rock alerts to the phone = edge >= 2% only, as a MANUAL bet alert
                            hr_scanner.count_push(HRS, cfg["label"], a.get("conv"), now_utc(), "alert",
                                                  mk=("totals" if a.get("kind") == "tot" else "spreads"),
                                                  ev=a.get("ev"), side=a.get("side"))
                            _cv = a.get("conv")
                            label = (f"HARD ROCK EDGE {a['evp']:+.1f}% vs Pinnacle fair - MANUAL BET: open Hard Rock, bet only if "
                                     "this price is still there; check the max bet it allows"
                                     + (f" | Pinnacle {a['pin_line']:g} vs this bet {a['pt']:g}"
                                        if a.get("pin_line") is not None and a.get("pt") is not None else "")
                                     # Nov 5 (Peter's correction): conv 0 and conv None are BOTH falsy, so the old
                                     # branch lumped them together and mislabelled the one verified kind. Separate:
                                     # conv == 0 is the same-line comparison, conv None has no line to convert at all
                                     # (run / puck line - a price move at a fixed 1.5), conv > 0 is UNVERIFIED.
                                     + (" | No line conversion - run/puck-line price comparison." if _cv is None
                                        else " | same line as Pinnacle, no conversion" if _cv == 0
                                        else f" | EV CONVERTED {_cv:g} pt from Pinnacle's number - treat the % as UNVERIFIED"))
                        # HR1 (Peter, 17 Nov 2026): a MANUAL Hard Rock college-basketball play, pushed so he can place
                        # it himself. FIRST alert per game/market/side only (not repeat), matching the backtested
                        # population. Claude places NOTHING at Hard Rock on any lane, so this changes no bot behaviour:
                        # it is a notification only, and it reaches Telegram as well as ntfy because Peter asked for it
                        # there ("send alerts to telegram this way i manualy play them"). Labelled MANUAL so it can
                        # never read as a bot play. UNITS-ONLY evidence - see agree_rules.hr1.
                        if hr1_ok:
                            hr1_sent = True   # the push below runs: notify() is selected whenever hr1_ok
                            # Nov 18 (Peter): HR1's FIRST live push quoted Hard Rock Under 132.5 (-110) while Hard
                            # Rock's board showed 129.5 (-105) two minutes later - a play that did not exist, with a
                            # real stake attached. The line/price pairing is NOT the cause: each book contributes one
                            # (point, price) tuple from its own main total and they are never mixed. So the FEED's
                            # Hard Rock quote disagreed with Hard Rock's board, and nothing stored lets us say whether
                            # it was stale or simply wrong. This records the quote we acted on, so the next mismatch
                            # is provable instead of re-argued. Captures only; changes no eligibility and no push.
                            a["hr1_quote"] = {"book": a.get("book"), "point": a.get("pt"), "price": a.get("price"),
                                              "after_fee": net(a["price"], a["book"], cfg["label"]),
                                              "sharp_line": a.get("pin_line"), "alert_utc": now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"),
                                              "other_books": [x[2] for x in (a.get("offers") or [])]}
                            # Nov 18: the push now states the EXACT line this alert believes Hard Rock is showing, and
                            # says to abandon the bet if the board disagrees. "bet only if this price is still there"
                            # was not enough on 18 Nov: the board was 3 points away, which reads as a different market
                            # rather than a moved price, and the instruction did not tell him to stop.
                            _q = a.get("hr1_quote") or {}
                            _unv = (a.get("hr1_verify_status") == "unverified")
                            # Nov 19 (Peter, item 4). Three corrections, wording only - HR1 stays
                            # manual-only and no order code touches it (HR1 appears nowhere in
                            # executor.py).
                            #  * the confirming book is NAMED when there is one, instead of the
                            #    message being silent about corroboration unless it is missing.
                            #  * other books' numbers are marked CONTEXT ONLY so a nearby line on
                            #    a different number cannot read as price verification.
                            #  * "log it to Muse as source HR1" is gone: Peter took Muse out of
                            #    the betting project on 12 Nov. There is no inbound Telegram
                            #    handler in this repo - no getUpdates, no webhook - so a "reply
                            #    CONFIRMED" instruction would be one nothing could receive or
                            #    record. It says to record it through the approved tracking
                            #    process instead, and an alert is never itself a bet.
                            _conf = a.get("hr1_confirm_book")
                            _ctx = a.get("hr1_other_lines")
                            label = ((f"HR1 PASS - NOT A PLAY: a later trigger, OPPOSITE of the earlier alert "
                                      f"{describe(opp[0])}. First trigger governs (Peter, Dec 2) - DO NOT BET. "
                                      "Logged for the record only. " if not hr1_first else "")
                                     + ("[HR1 - MANUAL - UNVERIFIED] no other book sits on this number, so the price "
                                      "is NOT corroborated - check the board carefully. " if _unv else "")
                                     + (f"HR1 MANUAL BET at HARD ROCK: " if hr1_first else "HR1 (PASS) at HARD ROCK: ")
                                     + f"{a['text'].split(' at ')[0]}"
                                     + (hr1_minimum(a['text'].split(' at ')[0].split(' (')[0], _q.get('price'),
                                                    now_utc())[0] if hr1_first else "")
                                     + f" | TRIGGER SOURCE: Hard Rock"
                                     + (f" | CONFIRMING BOOK: {_conf}" if _conf and not _unv
                                        else " | CONFIRMING BOOK: none on this exact line - UNVERIFIED")
                                     + (f" | other books (CONTEXT ONLY, not price verification): {_ctx}" if _ctx else "")
                                     + f" | CHECK HARD ROCK LIVE BOARD. DO NOT BET UNLESS THE EXACT HR LINE AND"
                                     f" PRICE ARE AVAILABLE: the main number must be {_q.get('point')}"
                                     f" at {_q.get('price')}. DO NOT BET if the board shows a different number -"
                                     f" that is a bad quote, not a moved line. (sharp ref {_q.get('sharp_line')})"
                                     " | check the max it allows"
                                     " | THIS IS AN ALERT, NOT A BET: if you place it, record it through the"
                                     " approved tracking process - nothing here records it for you")
                        # Nov 12 (Peter: "only actionable and live notifications", then "triggers ... on anything that
                        # goes live"): the phone gets the TRIGGER for every live (phase-1) play on ntfy AND Telegram, then
                        # the executor's LIVE PLAY and the fill. PAPER alerts stay muted (PUSH_SHARP_ALERTS=on unmutes them).
                        # Dec 4 (Peter): a monitor-grade push (phase-1 trigger or PUSH_SHARP) only goes out at a
                        # pushing grade; HR1 and the HR mispricing ping are their own lanes and are never muted here.
                        _push = ((PUSH_SHARP or p1_ok) and grade_pushes(grade)) or hr_ev or hr1_ok
                        if (PUSH_SHARP or p1_ok) and not grade_pushes(grade) and not (hr_ev or hr1_ok):
                            print(f"push muted (grade {grade}, paper-only from Dec 4): {a['text']} | {a['game']}")
                        if hr1_ok and hr1_first and _push:
                            # Dec 12 (Peter, 11:08 AM: "I look at telegram. You need to make those stand out. It's too much
                            # to read - we said clean up messages"). An HR1 play is now SHORT and LOUD, most important
                            # first: the bet and the book, then game and time, stake, the one rule that matters (exact
                            # number and price or better, else no bet) and whether another book confirms it. Same text on
                            # ntfy and Telegram. Eligibility, the quote check and the record are unchanged - wording only.
                            _hb = a['text'].split(' at ')[0].split(' (')[0]
                            try:
                                _hp = f"{int(_q.get('price')):+d}"
                            except (TypeError, ValueError):
                                _hp = str(_q.get('price'))
                            notify(f"{a['game']} - {a['start']}",
                                   f"{bet_size(a['price'], a['book'])}\n"
                                   f"ONLY at {_q.get('point')} and {_hp} or better - anything else = NO BET\n"
                                   + ("\u26a0\ufe0f UNVERIFIED - no other book on this number\n" if _unv
                                      else (f"Confirmed by {_conf}\n" if _conf else ""))
                                   + f"Starts in {lead_text(lead)}" + (" - LATE" if late else ""),
                                   red=late, extra_tags=("rotating_light",),
                                   headline=f"\U0001F6A8 HR1 BET NOW: {_hb} {_hp} @ HARD ROCK",
                                   live=True, priority="urgent")
                            # Dec 14 (Peter: "Anything manual goes there"): copy to the Manual Alerts chat
                            try:
                                import manual_chat
                                manual_chat.send(f"\U0001F6A8 HR1 BET NOW: {_hb} {_hp} @ HARD ROCK\n{a['game']} - {a['start']}\n"
                                                 f"{bet_size(a['price'], a['book'])}\n"
                                                 f"ONLY at {_q.get('point')} and {_hp} or better - anything else = NO BET\n"
                                                 + ("\u26a0\ufe0f UNVERIFIED - no other book on this number\n" if _unv
                                                    else (f"Confirmed by {_conf}\n" if _conf else ""))
                                                 + f"Starts in {lead_text(lead)}" + (" - LATE" if late else ""))
                            except Exception:
                                pass
                        else:
                          (notify if _push else (lambda *x, **y: print("push muted: paper alert logged only")))(
                               ("LIVE " if p1_ok else ("HR1 MANUAL " if hr1_first else "HR1 PASS ") if hr1_ok else "HR MISPRICE " if hr_ev else "PAPER ") + f"Sharp alert {cfg['label']}" + (" LATE" if late else ""),
                               f"{label}\n{a['text']}\n{bet_size(a['price'], a['book'])}{prior_note}\n{a['game']}{tag}, {a['start']}\n{a['why']}\n"
                               f"Grade {grade} ({score}/100) | "
                               + (f"LATE: starts in {lead_text(lead)}" if late else f"starts in {lead_text(lead)}"),
                               red=late, yellow=(not late) and bool(prior or (repeat and REPEAT_MODE != "mute")),   # late = red only
                               extra_tags=("white_check_mark",) if p1_ok else (("mag",) if (hr_ev or hr1_ok) else ("page_facing_up",)),
                               headline=f"{a['game']} \u2014 {a['text'].split(' at ')[0]} @ {nm(a['book'])}"
                                        + (hr1_minimum(a['text'].split(' at ')[0].split(' (')[0], a.get('price'))[1]
                                           if (hr1_ok and hr1_first) else ""),
                               live=p1_ok or hr1_ok)   # Nov 17: HR1 mirrors to Telegram (Peter asked); mirror flag only
                    st["alerted"][a["id"]] = time.time()
                    e = {k: a[k] for k in ("id", "ev", "game", "kind", "side", "pt", "price", "book", "conf", "nconf", "cby", "evp", "fade", "prices")}
                    e["pin_drop"] = a.get("pin_drop")   # Dec 14: HR1 tightened to Pinnacle drops >= 2.5 - graded forward
                    e.update({k: a.get(k) for k in ("q_recv", "q_pin_lu", "q_book_lu") if a.get(k)})
                    # Nov 18: this projection is a FIXED key list, so a field set on the live alert dict is dropped
                    # unless it is named here. That is why the Navy row exported hr1_verified: None after the gate
                    # had already blocked it and printed the reason - the verdict never reached the record.
                    # Dec 16: hr1_would_flag added - the Dec 15 pause set it on the live dict only, so the paused HR1 forward
                    # record it promised ("the would-flag verdict is kept on the row") was never saved.
                    for _k in ("hr1_verified", "hr1_verify_status", "hr1_verify_why", "hr1_would_flag"):
                        if _k in a:
                            e[_k] = a[_k]
                    e.update(sport=cfg["label"], start=a["commence"], t=time.time(), lead=round(lead), late=late,
                             score=score, grade=grade)
                    # Nov 17: record the push only where it HAPPENED. hr1_ok means eligible; an eligible Hard Rock
                    # spread dog still falls to the hr_dog skip (Peter, Nov 3) and reaches no push, so writing
                    # hr1_pushed from eligibility alone would claim a phone alert that was never sent.
                    if hr1_pass:
                        e["hr1_first_trigger"] = False
                        record_hr1_push({"source": "pass_not_pushed", "alert_utc": iso(now_utc()),
                                         "game": a["game"], "kind": a["kind"], "bet": a["text"].split(" at ")[0],
                                         "hr_line": a.get("pt"), "hr_price": a.get("price"), "pin_line": a.get("pin_line"),
                                         "start_utc": a["commence"], "mins_before_tip": round(lead),
                                         "quote_check": a.get("hr1_verify_status"), "first_trigger": False,
                                         "play": False, "sent": False, "earlier_alert": describe(opp[0])})
                    if hr1_sent:
                        e["hr1"] = True
                        e["hr1_first_trigger"] = hr1_first
                        _q = a.get("hr1_quote") or {}
                        record_hr1_push({"source": "push", "alert_utc": _q.get("alert_utc") or iso(now_utc()),
                                         "game": a["game"], "kind": a["kind"], "bet": a["text"].split(" at ")[0],
                                         "hr_line": a.get("pt"), "hr_price": a.get("price"),
                                         "pin_line": _q.get("sharp_line"), "start_utc": a["commence"],
                                         "mins_before_tip": round(lead),
                                         "quote_check": a.get("hr1_verify_status"),
                                         "first_trigger": hr1_first,
                                         "play": hr1_first})
                    if is_t25 is not None:
                        e["t25"] = is_t25
                        e["muted"] = bool(is_t25 is False and NCAAF_TOP25 == "filter")
                    if hr_dog(a):   # Nov 3 (Peter yes, item 34): logged and graded, never sent
                        e["muted"] = True
                        e["mute_why"] = "hr_spread_dog"
                    e["close"] = close_value(e, vals)
                    # one scorecard entry per bet, even if the line keeps moving
                    if not repeat:
                        st["log"].append(e)
                    # every alert, repeats included (the record above still counts one bet per game/market/side)
                    st.setdefault("sent", []).append(dict(e, repeat=repeat, text=a["text"], why=a["why"],
                                                          pushed=not e.get("muted") and not (late and LATE_MODE == "mute")
                                                          and not (repeat and REPEAT_MODE == "mute")))
                    sent += 0 if ((is_t25 is False and NCAAF_TOP25 == "filter") or (late and LATE_MODE == "mute")
                                  or (repeat and REPEAT_MODE == "mute") or hr_dog(a)) else 1
            h["obs"].append([time.time(), vals])

    # Tidy: drop started games and old alert keys.
    st["hist"] = {k: v for k, v in st["hist"].items() if parse_iso(v["start"]) > n}
    st["alerted"] = {k: t for k, t in st["alerted"].items() if t > time.time() - 3 * 86400}
    st["log"] = [e for e in st["log"] if parse_iso(e["start"]) > n - timedelta(days=LOG_DAYS)]
    st["sent"] = [e for e in st.get("sent", []) if parse_iso(e["start"]) > n - timedelta(days=LOG_DAYS)]
    try:   # Nov 4 9:09 (Peter): max bet from his ntfy "max <n>" (private state), auto grade, summary
        hr_scanner.attach_max(HRS, st.setdefault("hr_private", {}), NTFY_TOPIC)
        hr_scanner.grade(sys.modules[__name__], HRS, now_utc())
        hr_scanner.summary(HRS)
    except Exception as _x:
        print(f"hr scanner grade skipped: {str(_x)[:60]}")
    save_state(st)
    try:
        hr_scanner.save(HRS, time.time())
        print(f"hr scanner: {len(HRS['sightings'])} sightings logged")   # counts only
    except Exception as _x:
        print(f"hr scanner save failed: {str(_x)[:60]}")
    try:
        odds_screen.save(RETAIL, SHARP, NAMES, st.get("remaining"))
    except Exception as _x:
        print(f"odds screen save failed: {str(_x)[:60]}")
    FEED["alerts_sent"] = sent   # so "0 alerts" can be read as healthy-and-quiet, not as a dead feed
    write_summary(st, n)
    write_alerts_file(st, n)
    if sent:   # Oct 25: wake the executor right away instead of waiting for its 5-minute timer
        open("wake_executor", "w").write(str(sent))
    print(f"Done. Alerts sent: {sent}. Credits left: {st.get('remaining')}")


if __name__ == "__main__":
    run()
