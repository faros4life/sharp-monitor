#!/usr/bin/env python3
"""
Bet Tracker, PRIVATE (Nov 1, 2026; Peter: "I want it private"). Built in GitHub Actions next to the Bets Board and
published at faros4life.github.io/sharp-monitor/tracker/, but EVERYTHING on the page is encrypted (AES-GCM, key from
PBKDF2 of the TRACKER_PASSPHRASE secret). The browser decrypts it after Peter types the passphrase once; anyone else
sees a locked box. The persisted bet history (tracker/state.enc) is encrypted the same way. Public log: counts only.

What it shows (Muse's spec, VALUE LAB Nov 1):
  tiles: settled profit Today / This week (Mon-Sun) / This month, ET, from the books' own settled numbers
         (ProphetX trades, Kalshi settlements, Polymarket US settlement activities); Novig settled = graded from finals
         until the home runner sends Novig's own numbers (marked "graded").
  LIVE: open bets on started games with score, period, clock and a COVERING / BEHIND / HOLDING read.
  UPCOMING: open bets on games not started.  SETTLED: this week's settled bets with signed profit.
Every bet: book, bet, stake, to pay, source (bot when it matches the executor's own ledger, else Peter).
Not on the page: balances, bankroll, Street Value card, pool picks, executor internals.
"""
import base64
import collections
import hashlib
import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
STATE = "tracker/state.enc"
OUT = os.environ.get("TRACKER_OUT", "site/tracker")
PASS = (os.environ.get("TRACKER_PASSPHRASE") or "").encode()
ITER = 250_000
LOG = {}   # source -> "ok n" / "failed" (counts only)


# ------------------------------------------------------------------ crypto (same format as the page's WebCrypto)
def _key(salt):
    return hashlib.pbkdf2_hmac("sha256", PASS, salt, ITER, 32)


def enc(obj):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(salt)).encrypt(iv, json.dumps(obj, separators=(",", ":")).encode(), None)
    return {"s": base64.b64encode(salt).decode(), "i": base64.b64encode(iv).decode(), "c": base64.b64encode(ct).decode(), "n": ITER}


def dec(blob):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, iv, ct = (base64.b64decode(blob[k]) for k in ("s", "i", "c"))
    return json.loads(AESGCM(_key(salt)).decrypt(iv, ct, None))


# ------------------------------------------------------------------ helpers
def num(x):
    if isinstance(x, dict):
        x = x.get("value")
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def tparse(t):
    if t in (None, ""):
        return None
    try:
        if isinstance(t, (int, float)) or str(t).isdigit():
            t = float(t)
            return datetime.fromtimestamp(t / 1000 if t > 1e11 else t, timezone.utc)
        return datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except Exception:
        return None


def american_to_p(a):
    a = float(a)
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


def p_to_american(p):
    if not p or not 0 < p < 1:
        return None
    return round(-100 * p / (1 - p)) if p >= 0.5 else round(100 * (1 - p) / p)


WORDS = re.compile(r"[a-z0-9]+")
STOP = {"at", "vs", "v", "the", "fc", "game", "points", "point", "goals", "wins", "by", "over", "under", "not", "total",
        "full", "scored", "spread", "moneyline", "ml", "and", "of"}


WEAK = {"state", "st", "tech", "university", "college", "north", "south", "east", "west", "central", "new", "city"}   # Nov 3:
# shared by many schools/teams, so they never pin a bet to a game by themselves (match_game only)


def toks(s):
    return {w for w in WORDS.findall((s or "").lower()) if w not in STOP and not w.replace(".", "").isdigit() and len(w) > 1}


def same_event(a, b):
    """(ok, why) - do these two rows name the SAME GAME? ONE definition, used by the writer
    (mark_manual_dups) and by the reader (clv_selection.row_key).

    Nov 14. mark_manual_dups linked on book + stake-to-the-cent + 90 minutes with no identity
    test at all, and mis-linked across leagues: mn|3ed1b8065067 (Charlotte @ Phoenix, NBA,
    Nov 12) -> nv|01a16b28 (Ohio State @ USC, NCAAF, Oct 31). Two people betting the same
    round number on the same exchange within the hour is ordinary, so price and time can never
    establish identity.

    GAME TOKENS MUST OVERLAP - that is the positive evidence, and nothing substitutes for it.
    A league named on BOTH sides must agree; a league missing on either side cannot confirm the
    link and does NOT veto it, because manual notes often carry no league and a veto there would
    silently un-dedupe the page (Peter, Nov 6: "a lot of dupes on the tracker"). WEAK tokens are
    stripped first: 'state'/'north'/'new' are shared by too many schools to pin a game.
    """
    la, lb = str((a or {}).get("league") or "").strip(), str((b or {}).get("league") or "").strip()
    if la and lb and la.upper() != lb.upper():
        return False, f"different leagues ({la} vs {lb})"
    ta, tbk = toks((a or {}).get("game")) - WEAK, toks((b or {}).get("game")) - WEAK
    if not ta or not tbk:
        return False, "one side names no game, so identity cannot be verified"
    shared = ta & tbk
    if not shared:
        return False, f"no shared game token ({'/'.join(sorted(ta)[:3])} vs {'/'.join(sorted(tbk)[:3])})"
    return True, ("same game: " + "+".join(sorted(shared)[:3])
                  + ("" if (la and lb) else "; league unnamed on one side"))


# ------------------------------------------------------------------ bet text -> what has to happen
def parse_bet(text, flip=False):
    """('total', 'OVER'|'UNDER', line) | ('spread', team_text, line) | ('ml', team_text, None) | None.
    Handles book wording: 'Under 43.5', 'Celtics -5.5 (-130)', 'Boston wins by over 5.5 points', 'NOT Over 42.5 points',
    'Phoenix wins', 'Celtics ML'. flip=True means the held side is the NO / short side."""
    s = re.sub(r"\(\s*[+-]?\d+\s*\)", "", text or "").strip()
    neg = flip
    if s.upper().startswith("NOT "):
        neg, s = not neg, s[4:]
    m = re.search(r"\b(over|under)\s+(\d+(?:\.\d+)?)", s, re.I)
    if m and not re.search(r"wins by", s, re.I):
        side = m.group(1).upper()
        if neg:
            side = "UNDER" if side == "OVER" else "OVER"
        return ("total", side, float(m.group(2)))
    m = re.search(r"^(.*?)\s+wins by (?:over|more than)\s+(\d+(?:\.\d+)?)", s, re.I)
    if m:   # Kalshi spread: YES = team covers -line; NO = the other team +line
        return ("spread", m.group(1).strip(), -float(m.group(2)), neg)
    m = re.search(r"^(.*?)\s+([+-]\d+(?:\.\d+)?)\s*$", s)
    if m:
        return ("spread", m.group(1).strip(), float(m.group(2)), neg)
    m = re.search(r"^(.*?)(?:\s+wins|\s+ml|\s+moneyline)?\s*$", s, re.I)
    if m and m.group(1).strip():
        return ("ml", m.group(1).strip(), None, neg)
    return None


# ------------------------------------------------------------------ ESPN scores
LEAGUES = {"NFL": "football/nfl", "NCAAF": "football/college-football", "NBA": "basketball/nba", "NHL": "hockey/nhl",
           "MLB": "baseball/mlb", "NCAAB": "basketball/mens-college-basketball", "WNBA": "basketball/wnba"}


def _espn_get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def _espn_terminal(ev):
    """A game whose state can no longer change: final, or postponed/cancelled - ESPN files both of
    those under state 'post'. 'pre' or 'in' means the slate is still moving."""
    stt = (ev.get("status") or {}).get("type") or {}
    return bool(stt.get("completed")) or stt.get("state") == "post"


def espn_verified(data, d, now_et=None):
    """Nov 19 (Peter: only verified complete historical scoreboards may be treated as settled -
    incomplete or failed responses must stay eligible for retries). All three required:
      - well formed: a dict carrying an 'events' LIST. A failed fetch is None and a truncated one
        carries no 'events', so neither can ever qualify;
      - the date is strictly before today in ET, so the slate cannot still gain or move a game;
      - every event on it is terminal.
    Emptiness is deliberately NOT judged here: an empty slate is well formed and vacuously terminal,
    which is also what a silent upstream glitch looks like, so espn_games additionally requires a
    game somewhere on the date before reporting it complete."""
    if not isinstance(data, dict):
        return False
    evs = data.get("events")
    if not isinstance(evs, list):
        return False
    if d.strftime("%Y%m%d") >= (now_et or datetime.now(ET)).strftime("%Y%m%d"):
        return False
    return all(_espn_terminal(ev) for ev in evs)


def espn_games(days, leagues=None, complete=None):
    """complete: optional set, filled with the '%Y%m%d' dates whose slate is settled for good -
    every league job for that date came back verified complete AND the date has at least one game
    somewhere. A caller that has already matched a row against such a date never needs to fetch it
    again. Only populated on a full sweep: with a `leagues` filter the other leagues were not read,
    so nothing can be said about the date as a whole."""
    from concurrent.futures import ThreadPoolExecutor
    jobs = []           # (league, url, date key, date)
    for lg, path in LEAGUES.items():
        if leagues and lg not in leagues:
            continue
        for d in days:
            dk = d.strftime("%Y%m%d")
            url = f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={dk}&limit=400"
            if lg == "NCAAF":
                url += "&groups=80"
            jobs.append((lg, url, dk, d))
            # Nov 6 (Peter: a UCLA row had no ESPN feed and so could not auto-settle). ESPN's
            # college-basketball scoreboard returns a PARTIAL slate without a groups filter, the
            # way college football needs groups=80. groups=50 is Division I. This is an EXTRA
            # fetch merged with the default, never a replacement, so coverage can only grow -
            # and the merge below dedupes on the ESPN event id, so a game in both costs nothing.
            if lg == "NCAAB":
                jobs.append((lg, url + "&groups=50", dk, d))
    with ThreadPoolExecutor(max_workers=8) as pool:   # Nov 2 (Peter: tracker too slow): fetch the scoreboards in parallel
        got = list(pool.map(lambda j: _espn_get(j[1]), jobs))
    now_et = datetime.now(ET)
    games, seen_ids = [], set()
    settled, on_date = {}, {}      # date key -> every job verified / games seen, any league
    for (lg, url, dk, d), data in zip(jobs, got):
        settled[dk] = settled.get(dk, True) and espn_verified(data, d, now_et)
        on_date.setdefault(dk, 0)
        if data is None:
            continue
        for ev in data.get("events") or []:
            on_date[dk] += 1                    # does the DATE have a card? counted before the dedupe,
            if ev.get("id") is not None:        # or a repeated id would make a real date look empty
                if (lg, ev["id"]) in seen_ids:  # one game, one row, however many feeds carry it
                    continue
                seen_ids.add((lg, ev["id"]))
            comp = (ev.get("competitions") or [{}])[0]
            teams = []
            for c in comp.get("competitors") or []:
                t = c.get("team") or {}
                names = " ".join(str(t.get(k) or "") for k in ("displayName", "shortDisplayName", "name", "location", "abbreviation"))
                teams.append({"home": c.get("homeAway") == "home", "names": names, "toks": toks(names),
                              "abbr": (t.get("abbreviation") or "").lower(), "score": num(c.get("score")) or 0,
                              "short": t.get("shortDisplayName") or t.get("displayName") or "",
                              "full": t.get("displayName") or t.get("shortDisplayName") or ""})
            st = (ev.get("status") or {}).get("type") or {}
            games.append({"league": lg, "id": ev.get("id"), "start": ev.get("date"), "teams": teams,
                          "state": st.get("state"), "detail": st.get("shortDetail") or st.get("detail") or "",
                          "final": bool(st.get("completed")), "period": (ev.get("status") or {}).get("period"),
                          "clock": (ev.get("status") or {}).get("displayClock")})
    if complete is not None and not leagues:
        complete.update(dk for dk, okd in settled.items() if okd and on_date.get(dk))
    LOG["espn"] = f"ok {len(games)} ({len(jobs)} reads, {sum(1 for v in settled.values() if v)} dates settled)"
    return games


def pin_bad(b, gs=None):
    """Nov 3 (Peter: Monday settleds off): a game that started 8 h+ before the tracker first saw the bet open is not
    its game (Seattle -10.5 placed Nov 3 for Sun Nov 8 had been pinned to, and graded on, Monday's Bears @ Seahawks)."""
    gs = gs or tparse(b.get("game_start"))
    fs = tparse(b.get("placed")) or tparse(b.get("first_seen"))   # manual notes: the note's send time
    return bool(gs and fs and gs < fs - timedelta(hours=8))


POLITICS = re.compile(r"\b(senate|house|governor|president|election|winner\?)")


def is_politics(bet):
    """A politics market is not a game, whatever league string got attached to it.

    Nov 8: this test used to be guarded by `not bet.get("league")`, so it only protected a row with
    NO league. lg_of() substring-matches a Kalshi TICKER, which is one glued string, so a politics
    ticker can come out of read_kalshi() already carrying a sports league - and then the guard was
    skipped, match_game's `bet["league"] != g["league"]` filter narrowed to that league, and a Senate
    bet got pinned to a college football game and shown as NCAAF on the tracker. The text decides
    whether something is a game; the league field does not get a vote."""
    return bool(POLITICS.search(f"{bet.get('game')} {bet.get('bet')}".lower()))


def match_game(bet, games, near=None):
    """near: a datetime the game must start within 36 h of (settled bets: their settle time), so an old bet is never
    pinned to this week's game between the same teams."""
    if is_politics(bet):
        return None   # Nov 6: a politics market ("Michigan Senate winner?") is not a game (it was pinned to C Michigan vs E Michigan)
    bt = (toks(bet.get("game")) | toks(bet.get("bet"))) - WEAK
    best, score, tsc = None, 0, 0
    for g in games:
        if bet.get("league") and bet["league"] != g["league"]:
            continue
        if near is None and pin_bad(bet, tparse(g.get("start"))):
            continue
        if near is not None:
            gs = tparse(g.get("start"))
            if not gs or abs((gs - near).total_seconds()) > 36 * 3600:
                continue
        hits = sum(1 for t in g["teams"] if (t["toks"] & bt) or (t["abbr"] and t["abbr"] in bt))
        ts = sum(len(t["toks"] & bt) for t in g["teams"])   # Nov 3: more shared name words wins a tie (BYU vs Kent St/Sac St)
        if hits > score or (hits == score and ts > tsc) or (hits == score and ts == tsc and best and g["start"] and bet.get("date")
                                                             and g["start"][:10] == bet["date"]) \
                or (hits == score and ts == tsc and best and near is None and g.get("start") and best.get("start") and
                    tparse(g["start"]) < tparse(best["start"])):   # Nov 3: an open bet is on the NEXT game, not a later one
            best, score, tsc = g, hits, ts
    return best if score >= 2 or (score == 1 and bet.get("league")) else None


def team_of(text, g):
    tt = toks(text)
    for t in g["teams"]:
        if t["toks"] & tt or (t["abbr"] and t["abbr"] in tt):
            return t
    return None


def read_status(bet, g):
    """(status text, outcome if final: W/L/P/None)."""
    pb = parse_bet(bet.get("bet"), bet.get("flip"))
    if not g or not pb or len(g["teams"]) != 2:
        return ("", None)
    a, b = g["teams"]
    tot = a["score"] + b["score"]
    if pb[0] == "total":
        side, line = pb[1], pb[2]
        if g["final"]:
            return (f"final {int(tot)}", "P" if tot == line else ("W" if (tot > line) == (side == "OVER") else "L"))
        proj = None
        frac = elapsed(g)
        if frac and frac > 0.05:
            proj = tot / frac
        hold = None if proj is None else ((proj > line) == (side == "OVER"))
        txt = f"{int(tot)} now" + (f", pace {proj:.0f} vs {line:g}" if proj else "")
        return (txt + ("" if hold is None else (" HOLDING" if hold else " NOT HOLDING")), None)
    t = team_of(pb[1], g)
    if not t:
        return ("", None)
    o = b if t is a else a
    neg = pb[3]
    if pb[0] == "spread":
        line = pb[2]
        if neg:   # NO on "team -x" = the other team +x
            t, o, line = o, t, -line
        cushion = t["score"] + line - o["score"]
        if g["final"]:
            return (f"final {int(t['score'])}-{int(o['score'])}", "P" if cushion == 0 else ("W" if cushion > 0 else "L"))
        return (f"{'COVERING' if cushion > 0 else 'BEHIND' if cushion < 0 else 'PUSH'} by {abs(cushion):g}", None)
    if neg:
        t, o = o, t
    lead = t["score"] - o["score"]
    if g["final"]:
        return (f"final {int(t['score'])}-{int(o['score'])}", "P" if lead == 0 else ("W" if lead > 0 else "L"))
    return (("WINNING" if lead > 0 else "LOSING" if lead < 0 else "TIED") + (f" by {abs(lead):g}" if lead else ""), None)


def elapsed(g):
    """Share of regulation played (for total pace)."""
    per = {"NFL": (4, 15), "NCAAF": (4, 15), "NBA": (4, 12), "WNBA": (4, 10), "NCAAB": (2, 20), "NHL": (3, 20), "MLB": (9, None)}
    n, mins = per.get(g["league"], (4, 12))
    p = g.get("period") or 0
    if not p or g["state"] != "in":
        return None
    if mins is None:
        return min(1.0, (p - 0.5) / n)
    c = str(g.get("clock") or "").strip()   # Nov 2: ESPN shows "0.0" at breaks and "45.3" in the last minute
    m = re.match(r"(\d+):(\d+(?:\.\d+)?)$", c)
    if m:
        left = int(m.group(1)) + float(m.group(2)) / 60
    elif re.match(r"\d+(?:\.\d+)?$", c):
        left = float(c) / 60
    else:
        left = mins / 2
    if re.match(r"(halftime|end of|end )", str(g.get("detail") or "").strip(), re.I):
        left = 0   # quarter / period break: the period is fully played
    left = max(0.0, min(float(mins), left))
    return min(1.0, ((min(p, n) - 1) * mins + (mins - left)) / (n * mins))


def attach(b, g):
    """Scoreboard fields for the card: league, both teams (away first) with scores, game state and clock."""
    if not g or len(g["teams"]) != 2:
        return
    a, h = sorted(g["teams"], key=lambda t: t["home"])
    b["league"] = b.get("league") or g["league"]
    b["teams"] = [{"name": a["full"], "score": int(a["score"])}, {"name": h["full"], "score": int(h["score"])}]
    b["g_state"], b["g_detail"] = g["state"], g["detail"]
    b["game_start"] = b.get("game_start") or g["start"]
    if g["final"]:
        b["teams_final"] = True


def score_line(g):
    if not g or len(g["teams"]) != 2:
        return ""
    a, b = sorted(g["teams"], key=lambda t: t["home"])
    sc = f"{a['short']} {int(a['score'])}, {b['short']} {int(b['score'])}"
    return sc + (f" · {g['detail']}" if g["state"] in ("in", "post") else "")


# ------------------------------------------------------------------ book reads (read-only)
def px_all_trades(call, max_pages=30):
    """(trades, pages, complete). ProphetX /v4/mm/get_trades returns 100 rows and a data.next_cursor (probe 16 Nov,
    px-page-probe on bc72aad: page 2 via the cursor returns another 100). The tracker read only page 1, so fills beyond
    it never became rows - a Nov 13 bot fill shown by ProphetX's matching detail had no tracker row. Follows the cursor
    to the end, keeps each trade id once. GET only; `call` is the existing client (px_live._call)."""
    import urllib.parse as up
    out, seen, cur, pages, seen_cur = [], set(), None, 0, set()
    while pages < max_pages:
        d = call("/v4/mm/get_trades" + ("?" + up.urlencode({"next_cursor": cur}) if cur else "")) or {}
        pages += 1
        data = d.get("data") if isinstance(d.get("data"), dict) else {}
        rows = data.get("trades") or []
        for t in rows:
            k = str((t or {}).get("id") or "")
            if k and k in seen:
                continue
            seen.add(k)
            out.append(t)
        cur = data.get("next_cursor") or None
        if not cur or not rows or cur in seen_cur:
            break
        seen_cur.add(cur)
    return out, pages, cur is None


def px_settled_profit(t, stake, placed_day):
    """Dec 16 (Muse's ProphetX audit vs this tracker): the venue's ACTUAL schedule, the same dates as
    executed_clv.px_actual_net. Before PX_FEE_FROM the per-trade fee field is 0 because the 2% of gains was debited as
    separate wallet "Fees" rows, so 2% of a win stays. From PX_FEE_FROM: ProphetX's own per-trade fee, win or lose
    (net = profit - fee; reproduces the three settled samples to the cent). A trade with no fee field keeps 2%."""
    from executed_clv import PX_FEE_FROM
    st = str(t.get("winning_status") or "").lower()
    fee = t.get("fee")
    actual = bool(placed_day) and placed_day >= PX_FEE_FROM and fee not in (None, "")
    fee = abs(float(fee)) if actual else 0.0
    if st in ("profit", "win", "won"):
        g = abs(float(t.get("profit") or 0))
        return round(g - fee if actual else g * 0.98, 2)
    if st in ("loss", "lose", "lost"):
        return -round(stake + fee, 2)
    return -round(fee, 2)


def read_prophetx():
    """(open bets, settled bets) from ProphetX trades (trading key)."""
    import px_live
    import positions as ps
    if not px_live.login():
        LOG["prophetx"] = "failed (login)"
        return [], []
    names = {}
    try:
        for h in ps.px_positions() or []:
            names[str(h.get("strike_id") or "")] = h
    except Exception:
        pass
    op, se = [], []
    _trades, _pages, _complete = px_all_trades(px_live._call)
    for t in _trades:
        st = str(t.get("winning_status") or "").lower()
        stake = px_live.stake_of(t)
        pr = int(t.get("price") or 0)
        win = stake * 100 / abs(pr) if pr < 0 else stake * pr / 100
        h = names.get(str(t.get("strike_id")))
        title = str(t.get("line_name") or t.get("selection") or "")
        # Nov 13 (Peter, priority 2): the league comes straight off the resolved strike, which
        # knows it because the strike was found by walking that league's events. Without it a row
        # can never match a fixture (_qualifies requires f["lg"] == lg) and its CLV is
        # unreachable forever. attach() still fills it from ESPN when the strike has none.
        b = {"id": f"px|{t.get('id')}", "book": "ProphetX", "league": (h or {}).get("league"),
             "game": (h or {}).get("game") or str(t.get("event_name") or ""),
             "bet": (h or {}).get("label") or title, "price": pr, "stake": round(stake, 2),
             "to_pay": round(stake + win * 0.98, 2), "date": (h or {}).get("date"), "placed": str(t.get("created_at") or ""),
             "strike": str(t.get("strike_id") or ""),   # Nov 6: fills of one bet share a strike -> one card
             "order_ref": str(t.get("order_id") or "")}   # P1-A: the venue's order id (px_live: a trade carries order_id)
        # Nov 12: carry ProphetX's own scheduled start onto the row. A SETTLED ProphetX row never
        # goes through attach(), which is what sets game_start for open bets off the live
        # scoreboard - so settled fills reached clv_ledger with no game_start at all, and its
        # pending loop ("if not gs: continue") skipped them before recording an attempt. That is
        # why four graded losses sit at clv None with tries None.
        # Set ONLY when the venue actually returned a start. Never derived from `date`, which
        # would be inventing a time of day for a closing-line read.
        _start = str((h or {}).get("start") or "")
        if _start:
            b["game_start"] = _start
        when = None
        for k in ("settled_at", "settle_time", "settled_time", "updated_at", "update_time", "matched_at", "created_at"):
            when = tparse(t.get(k))
            if when:
                break
        _pd = iso(tparse(t.get("created_at")) or tparse(t.get("matched_at")))
        _net = px_settled_profit(t, stake, (_pd or "")[:10])
        if st in ("profit", "win", "won"):
            se.append({**b, "result": "W", "profit": _net, "to_pay": round(stake + _net, 2), "settled": iso(when), "site": True})
        elif st in ("loss", "lose", "lost"):
            se.append({**b, "result": "L", "profit": _net, "settled": iso(when), "site": True})
        elif st in ("push", "void", "refund", "cancel", "cancelled"):
            se.append({**b, "result": "P", "profit": _net, "settled": iso(when), "site": True})
        else:
            op.append(b)
    LOG["prophetx"] = (f"ok {len(op)} open {len(se)} settled (pages {_pages}"
                       f"{'' if _complete else ', TRUNCATED at the page cap'})")
    return op, se


def k_name(tk):
    """KXNBAGAME-26OCT30DENPHX-PHX -> 'NBA DEN @ PHX (Oct 30)'."""
    m = re.match(r"KX([A-Z]+?)(GAME|SPREAD|TOTAL)-(\d\d)([A-Z]{3})(\d\d)([A-Z]+?)-", tk or "")
    if not m:
        return tk or ""
    teams = m.group(6)
    a, b = (teams[:len(teams) // 2], teams[len(teams) // 2:]) if len(teams) in (4, 6) else (teams, "")
    return f"{m.group(1)} {a} @ {b} ({m.group(4).title()} {int(m.group(5))})".replace(" @ ", " @ " if b else "")


def k_bet(tk, res):
    m = re.match(r"KX[A-Z]+?(GAME|SPREAD|TOTAL)-[^-]+-(.+)$", tk or "")
    if not m:
        return tk or ""
    kind, tail = m.group(1), m.group(2)
    if kind == "TOTAL":
        return f"Total {tail}"
    if kind == "SPREAD":
        mm = re.match(r"([A-Z]+)(\d+)", tail)
        return f"{mm.group(1)} -{int(mm.group(2)) - 0.5:g}" if mm else tail
    return f"{tail} ML"


def lg_of(text):
    t = (text or "").upper()
    for k, v in (("NCAAF", "NCAAF"), ("NCAAMB", "NCAAB"), ("NCAAB", "NCAAB"), ("WNBA", "WNBA"), ("NBA", "NBA"), ("NFL", "NFL"),
                 ("NHL", "NHL"), ("MLB", "MLB"), ("CFB", "NCAAF")):
        if k in t:
            return v
    return None


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if d else None


def venue_start_iso(get):
    """ISO start from a venue payload, or None. `get` is the payload's .get.

    Only fields that genuinely mean "when the game starts" are read, and the field lists are
    liquidity_monitor's (k_start / pm_start) rather than a second set of our own. Never derived from a
    DATE, a slug, a settle time or an expiry: all four would invent a time of day, and a wrong start
    pins the wrong closing tick. No field -> None, and the row stays unscored and counted, which is the
    behaviour we already have.
    """
    try:
        import liquidity_monitor as lm
    except Exception:
        return None
    for f in ("occurrence_datetime", "event_start_time", "game_start_time",   # Kalshi (lm.k_start)
              "gameStartTime", "startTime", "start_time", "scheduledStart"):  # Polymarket US / Novig shapes
        v = get(f)
        if not v:
            continue
        d = lm.pm_start(v) if isinstance(v, str) else None
        if d is not None:
            return iso(d)
    return None


def market_key(b):
    """The venue's own market identifier on a row, used to tie a SETTLED row to the OPEN row of the same
    bet. Kalshi and Polymarket US mint a settled row under a DIFFERENT id than the open one
    (`ks|TK|settled` vs `ks|TK|yes`), so unlike Novig - whose ids match and which therefore inherits
    game_start for free - those two lose the start time the open row had. This is what re-ties them."""
    bk = str(b.get("book") or "")
    t = str(b.get("ticker") or "").strip()
    if bk == "Kalshi" and t:
        return ("Kalshi", t)
    s = str(b.get("slug") or "").strip()
    if bk == "Polymarket US" and s:
        return ("Polymarket US", s)
    # Nov 18 (Peter): ProphetX is where the stuck rows actually are - 349 of the 353, against Kalshi's 3
    # and Polymarket US's 0. The Kalshi/PMUS reader asymmetry is real but it is NOT what that backlog is;
    # those two have small samples because there are few such bets. A settled ProphetX row never passes
    # through attach(), and read_prophetx sets game_start only when the venue itself returned a start, so
    # when it does not the row is stuck for good. strike_id groups the fills of ONE bet (Nov 6), so a
    # settled row can inherit from its own open sibling exactly as Kalshi does.
    k = str(b.get("strike") or "").strip()
    if bk == "ProphetX" and k:
        return ("ProphetX", k)
    return None


def inherit_game_start(bets):
    """Give a settled Kalshi / Polymarket US / ProphetX row the start time its own open row already carried.

    Source is the SAME venue and the SAME market id - the venue's own record, never a guess. Returns
    (adopted, still_missing) counts for the report. Sets nothing where no sibling row knows the start.

    IDENTITY IS VALIDATED, not assumed (Peter, 18 Nov). A market id is only a key; before a start time
    crosses from one row to another both rows must agree on the event:
      * a key whose donors disagree on game_start is AMBIGUOUS and adopts nothing - a duplicate or reused
        id must never pick a start at random;
      * where both rows name a league they must match;
      * where both rows name a game the team tokens must overlap.
    Any row that fails validation is left exactly as it is and stays counted as missing. Nothing here
    invents a timestamp, and no stake, fill, unit or CLV is touched.
    """
    donors = {}
    for b in bets.values():
        k = market_key(b)
        if k and b.get("game_start"):
            donors.setdefault(k, []).append(b)

    known, ambiguous = {}, set()
    for k, rows in donors.items():
        starts = {str(r.get("game_start")) for r in rows}
        if len(starts) > 1:        # same market id, two different start times: cannot be one event
            ambiguous.add(k)
            continue
        known[k] = rows[0]

    def same_event(a, b):
        la, lb = str(a.get("league") or "").strip(), str(b.get("league") or "").strip()
        if la and lb and la != lb:
            return False
        ta, tb_ = toks(a.get("game")) - WEAK, toks(b.get("game")) - WEAK
        if ta and tb_ and not (ta & tb_):
            return False
        return True

    adopted, missing = 0, 0
    for b in bets.values():
        if b.get("game_start"):
            continue
        k = market_key(b)
        if not k:
            continue
        src = known.get(k)
        if src is None or k in ambiguous or not same_event(b, src):
            missing += 1
            continue
        b["game_start"] = src["game_start"]
        b["game_start_src"] = "sibling row, same venue market id"
        adopted += 1
    return adopted, missing


def read_kalshi(since):
    import positions as ps
    op, se = [], []
    cur = None
    for _ in range(5):
        d = ps._kalshi_get("/portfolio/positions", {"limit": 200, "count_filter": "position", **({"cursor": cur} if cur else {})})
        for p in d.get("market_positions") or []:
            q = num(p.get("position_fp")) if p.get("position_fp") is not None else num(p.get("position"))
            if not q:
                continue
            tk = p.get("ticker") or ""
            cost = num(p.get("market_exposure_dollars"))
            if cost is None:
                cost = (num(p.get("market_exposure")) or 0) / 100
            mk = (ps.lm.get(f"{ps.K_API}/markets/{tk}") or {}).get("market") or {}
            et = mk.get("event_ticker") or tk.rsplit("-", 1)[0]
            try:
                title = ((ps.lm.get(f"{ps.K_API}/events/{et}") or {}).get("event") or {}).get("title") or ""
            except Exception:
                title = ""
            label = mk.get("yes_sub_title") or mk.get("subtitle") or mk.get("title") or tk
            pr = (cost / abs(q)) if q else None
            _bet = ("NOT " if q < 0 else "") + label
            # Nov 8: lg_of() reads the TICKER, one glued string, so a politics market could come back
            # with a sports league and show on the tracker as NCAAF. The market text is the authority
            # on whether this is a game at all; where it says politics, carry no league.
            _lg = None if is_politics({"game": title, "bet": _bet}) else lg_of(tk)
            _row = {"id": f"ks|{tk}|{'no' if q < 0 else 'yes'}", "book": "Kalshi", "game": title, "league": _lg,
                    "bet": _bet, "flip": False, "stake": round(cost, 2),
                    "to_pay": round(abs(q), 2), "price": p_to_american(pr), "date": ps._date(tk), "ticker": tk}
            # Nov 18: carry Kalshi's own scheduled start. Without it the row reaches clv_ledger with no
            # game_start and is never attempted ("no game_start on the row"), which is how 353 rows
            # accumulated against a scored basis of 149. Set ONLY from a real start field - never from
            # ps._date(tk), which knows the day but not the time of day.
            _gs = venue_start_iso((mk or {}).get)
            if _gs:
                _row["game_start"] = _gs
            op.append(_row)
        cur = d.get("cursor")
        if not cur:
            break
    items, cur = [], None
    for _ in range(20):
        prm = {"limit": 200, "min_ts": int(since.timestamp())}
        if cur:
            prm["cursor"] = cur
        d = ps._kalshi_get("/portfolio/settlements", prm)
        items += d.get("settlements") or []
        cur = d.get("cursor")
        if not cur:
            break
    for s in items:
        def dollars(k):
            v = num(s.get(k + "_dollars"))
            if v is not None:
                return v
            v = num(s.get(k))
            return v / 100 if v is not None else 0.0
        rev, cost, fee = dollars("revenue"), dollars("yes_total_cost") + dollars("no_total_cost"), num(s.get("fee_cost")) or 0.0
        p = rev - cost - fee
        se.append({"id": f"ks|{s.get('ticker')}|settled", "book": "Kalshi", "game": k_name(s.get("ticker")),
                   "bet": k_bet(s.get("ticker"), s.get("market_result")),
                   "stake": round(cost, 2), "to_pay": round(rev, 2), "result": "W" if p > 0 else "L" if p < 0 else "P",
                   "profit": round(p, 2), "settled": iso(tparse(s.get("settled_time"))), "site": True, "ticker": s.get("ticker")})
    LOG["kalshi"] = f"ok {len(op)} open {len(se)} settled"
    return op, se


def read_pmus(since):
    import pmus_activity as pa
    import positions as ps
    op, se = [], []
    d = pa.signed_get("/v1/portfolio/positions")
    items = []

    def walk(x, slug=None):
        if isinstance(x, dict):
            if isinstance(x.get("marketMetadata"), dict):
                items.append((x, slug))
                return
            for k, v in x.items():
                walk(v, k if isinstance(v, dict) else slug)
        elif isinstance(x, list):
            for v in x:
                walk(v, slug)
    walk(d)
    for p, slug in items:
        md = p["marketMetadata"]
        q = None
        for k in ("netPosition", "netPositionDecimal", "position", "qtyDecimal", "qty", "quantity"):
            if num(p.get(k)) is not None:
                q = num(p.get(k))
                break
        if not q:
            continue
        cost = num(p.get("cost")) or (abs(q) * (num(p.get("avgPx")) or 0))
        _ttl, _out = md.get("title") or "", md.get("outcome") or ""
        # Nov 8: same guard as the Kalshi path above - Polymarket carries plenty of politics markets,
        # and a slug fragment must not hand one a sports league.
        _row = {"id": f"pm|{md.get('slug') or slug}|{md.get('outcome')}", "book": "Polymarket US", "game": _ttl,
                "league": None if is_politics({"game": _ttl, "bet": _out}) else
                lg_of((md.get("eventSlug") or md.get("slug") or slug or "").split("-")[0]),
                "bet": _out, "flip": q < 0, "stake": round(cost, 2), "to_pay": round(abs(q), 2),
                "price": p_to_american(cost / abs(q)) if cost else None,
                "date": ps._date(md.get("eventSlug") or md.get("slug") or slug),
                "slug": str(md.get("slug") or slug or "")}   # Nov 18: ties the settled row back to this one
        # Nov 18: same fix as Kalshi above. gameStartTime is the field Polymarket US carries
        # (book_check.py reads it the same way); endDate is deliberately NOT in the chain - it is when
        # the market ENDS, and using it would pin a closing tick after the game.
        _gs = venue_start_iso(md.get)
        if _gs:
            _row["game_start"] = _gs
        op.append(_row)
    acts, params = [], {"limit": 100}
    for _ in range(30):
        dd = pa.signed_get("/v1/portfolio/activities", params)
        got = pa.items_of(dd)
        acts += got
        nc = pa.next_cursor(dd)
        oldest = min((pa.when(a) for a in got if pa.when(a)), default=None)
        if not got or not nc or (oldest and oldest < since):
            break
        params = {"limit": 100, nc[0] if nc[0] != "next" else "cursor": nc[1]}
    for a in acts:
        r = pa.row(a)
        if r["type"] != "SETTLEMENT" or r["pnl"] is None or not r["time_et"]:
            continue
        t = datetime.strptime(r["time_et"], "%Y-%m-%d %H:%M").replace(tzinfo=ET)
        if t < since:
            continue
        # Nov 18: pmus_activity.row() formats market as "title [marketSlug]", so the venue's own slug is
        # already in hand - carrying it lets inherit_game_start() tie this row to the open row that knew
        # the start time. Without it this row is a fresh id with no link back (unlike Novig, whose
        # settled id matches its open id and inherits game_start for free).
        _slug = r["market"].split(" [")[1].rstrip("]") if " [" in r["market"] else ""
        se.append({"id": f"pm|{r['market']}|{r['outcome']}|settled", "book": "Polymarket US", "game": r["market"].split(" [")[0],
                   "bet": r["outcome"], "stake": round(r["cost"] or 0, 2), "to_pay": round(r["amount"] or 0, 2),
                   "result": "W" if r["pnl"] > 0 else "L" if r["pnl"] < 0 else "P", "profit": r["pnl"],
                   "settled": iso(t), "site": True, "slug": _slug})
    LOG["polymarket_us"] = f"ok {len(op)} open {len(se)} settled"
    return op, se


NOVIG_FEE_MS = 1796083200000   # Dec 1, 2026 00:00 UTC: Novig's 0.03 take fee starts


def novig_take_fees(fills):
    """{(wallet, marketId, outcomeId): dollars of take fee}. Novig records a fill's cost WITHOUT its fee, though the wallet is
    debited for both. A fill within 30 seconds of its order (the order id carries its creation time) was a take and paid
    0.03 x payout x p x (1-p); a later fill was a resting bid being hit and paid nothing. Checked Dec 28 against every clean
    wallet-balance change since Dec 1: 134 of 135 to within 3 cents."""
    out = {}
    for f in fills or []:
        try:
            made = int(str(f["orderId"]).replace("-", "")[:12], 16)
            pay, cost, ts = float(f["qty"]) / 100, float(f["cost"]), float(f["ts"])
            if ts < NOVIG_FEE_MS or not 0 <= ts - made < 30000 or not 0 < cost < pay:
                continue
            k = (f.get("wallet"), f.get("marketId"), f.get("outcomeId"))
            out[k] = out.get(k, 0.0) + 0.03 * cost * (1 - cost / pay)
        except (KeyError, TypeError, ValueError):
            continue
    return out


def read_novig():
    import executor as ex
    import liquidity_monitor as lm
    import book_check as bc
    tok = ex.book_live._read_token()
    snap, age = ex._snap_read(tok)
    if age > 12:   # Nov 2: GitHub runs the home PC's 5-min schedule hours late -> ask for a fresh snapshot now (read-only)
        try:
            ex._snap_refresh()   # no-op without the dispatch credential; the next board run reads the fresh one
        except Exception:
            pass
    op = []
    import registry
    fl, why = registry.read_json("snapshot/novig_fills.json")
    if not isinstance(fl, dict) or not fl.get("fills"):
        raise RuntimeError(f"Novig fills unreadable ({why})")     # keep the rows already stored: never drop the fee for one run
    fees = novig_take_fees(fl["fills"])
    pos = snap.get("positions") or []
    ev_by, mk_by = {}, {}
    if pos:
        try:
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            evs, mks = bc.novig_catalog(now_ms - 12 * 3600 * 1000, now_ms + 9 * 86400 * 1000)
            ev_by = {e.get("eventId"): e for e in evs}
            mk_by = {m.get("marketId"): m for m in mks}
        except Exception:
            pass
    for p in pos:
        qty = (num(p.get("qty")) or 0) / 100   # Novig qty = payout in cents (qty 40000 = $400 to pay)
        nv_fee = round(fees.get((p.get("wallet"), p.get("marketId"), p.get("outcomeId")), 0.0), 2)
        cost = (num(p.get("cost")) or 0) + nv_fee      # what left the wallet
        game, side, league, start = "", "", None, None
        try:
            mk = mk_by.get(p.get("marketId")) or lm.get(f"{lm.NOVIG}/v3/public/catalog/markets/{p.get('marketId')}")
            side = next((o.get("name") for o in mk.get("outcomes") or [] if o.get("outcomeId") == p.get("outcomeId")), "") or ""
            ev = ev_by.get(mk.get("eventId")) or {}
            game = ev.get("description") or mk.get("description") or mk.get("title") or ""
            league = lm.N_LEAGUE.get((ev.get("league") or "").upper().strip())
            start = ev.get("startTime") or ev.get("start_time") or ev.get("scheduledStart")
            mt = bc.N_MKT.get((mk.get("marketType") or "").upper())
            if mt == "total" and side and not re.search(r"\d", side):
                strike = num(mk.get("strike"))
                side = f"{side} {strike:g}" if strike is not None else side
            elif mt == "spread" and side and not re.search(r"[+-]\d", side):
                strike = num(mk.get("strike"))
                idx = next((i for i, o in enumerate(mk.get("outcomes") or []) if o.get("outcomeId") == p.get("outcomeId")), 0)
                if strike is not None:
                    side = f"{side} {(strike if idx == 1 else -strike):+g}"
        except Exception:
            pass
        op.append({"id": f"nv|{p.get('marketId')}|{p.get('outcomeId')}", "book": "Novig", "game": game, "bet": side,
                   "league": league, "source": "bot" if p.get("wallet") == "sub" else None, "wallet": p.get("wallet"),
                   "nv_fee": nv_fee or None, "stake": round(cost, 2), "to_pay": round(qty, 2), "price": p_to_american(cost / qty) if qty and cost else None})
    se = []
    for r in snap.get("settled") or []:   # Nov 1: Novig's own settled numbers, written by the home PC
        res = {"WIN": "W", "LOSS": "L", "PUSH": "P"}.get(r.get("result"))
        if not res:
            continue
        nv_fee = round(fees.get((r.get("wallet"), r.get("marketId"), r.get("outcomeId")), 0.0), 2)
        cost, pay = (num(r.get("cost")) or 0) + nv_fee, num(r.get("payout")) or 0
        qty = (num(r.get("qty")) or 0) / 100   # Nov 2: Novig qty = payout in cents if it won (known for losses too)
        tp_ = pay if res != "L" else (qty or None)
        st = r.get("start")
        if isinstance(st, (int, float)) or str(st or "").isdigit():
            st = iso(tparse(st))
        se.append({"id": f"nv|{r.get('marketId')}|{r.get('outcomeId')}", "book": "Novig", "game": r.get("game") or "",
                   "bet": r.get("label") or "", "league": lm.N_LEAGUE.get(str(r.get("league") or "").upper().strip()),
                   "source": "bot" if r.get("wallet") == "sub" else None,   # main wallet: the bot ledger decides
                   "wallet": r.get("wallet"),
                   "nv_fee": nv_fee or None, "stake": round(cost, 2), "to_pay": round(tp_, 2) if tp_ else None,
                   "price": p_to_american(cost / tp_) if tp_ and cost and res in ("W", "L") else None, "result": res,
                   "profit": round(num(r.get("pnl")) - nv_fee if num(r.get("pnl")) is not None else pay - cost, 2),
                   "settled": iso(tparse(r.get("settledTs"))), "game_start": st, "site": True})
    LOG["novig"] = f"ok {len(op)} open {len(se)} settled (snapshot {age:.0f} min old)"
    return op, se


IMAP_CACHE = {"v": None, "b": {}, "m": {}}   # Nov 2: parsed emails by Gmail UID, kept in the encrypted state (fetch each once)
# Nov 19 (Peter): "Put a strict time bound on the Gmail fallback. It must never consume the entire
# board job." The step budget is 9 minutes; the four venue reads take ~12s, and the commit, board
# and frozen-call-log steps after it take ~7s. So the scan may have a large slice and still leave
# the job room to finish. A run that is KILLED skips "Commit lane log and encrypted tracker state",
# which is where IMAP_CACHE is persisted - so every killed run threw away the fetches it had just
# paid for and the next run started from nothing again. That is the loop that made this permanent:
# bounding the scan lets the state commit, and each run then fetches only what is still missing.
MANUAL_IMAP_BUDGET_S = float(os.environ.get("MANUAL_IMAP_BUDGET_S") or "240")
IMAP_T = {}   # seconds per IMAP step (log only)


def _uidvalidity(M):
    try:
        r = M.response("UIDVALIDITY")[1]
        return r[0].decode() if r and r[0] else None
    except Exception:
        return None


KEY_LANE = {}
KEY_LANE_CONFLICT = set()   # keys whose ledger rows name two different lanes: never labelled (fail closed)


def bot_row_lane(b):
    """The lane for a bot fill row from the keys it matches: exactly ONE lane, else None (two lanes, or a conflicted key)."""
    hits = [k for k in list(KEY_LANE) + list(KEY_LANE_CONFLICT) if bot_match(b, {k})]
    if any(k in KEY_LANE_CONFLICT for k in hits):
        return None
    lanes = {KEY_LANE[k] for k in hits}
    return next(iter(lanes)) if len(lanes) == 1 else None


def key_lane_put(row):
    """Label a bot key with the lane its REGISTRY / ledger row records (registry.row_lane: 'source' rules|board|r1|lane2 or a
    lane prefix on the key). executor.lane_of is NOT used here: it reads row['live'] as a dict, but ledger rows store 'live' as a
    BOOL, so it raised (lane lost) or fell back to LANE 1. An unknown source labels nothing; two lanes on one key -> conflict.
    Display / reporting only (tracker lane column, FUZZY bucket): nothing in execution reads KEY_LANE."""
    import registry as _rgk
    k = row.get("key")
    lane = _rgk.row_lane(row)
    if not k or not lane:
        return None
    name = {"rules": "LANE 1", "board": "BOARD V4", "r1": "R1", "lane2": "LANE 2"}.get(lane)
    if k in KEY_LANE_CONFLICT:
        return None
    if k in KEY_LANE and KEY_LANE[k] != name:
        KEY_LANE.pop(k, None)
        KEY_LANE_CONFLICT.add(k)
        return None
    KEY_LANE[k] = name
    return name


def bot_keys(M, days=2):
    """The bot's own bet keys (rows with a placed order) from its 'Bets LIVE:' emails - for tagging sources only.
    Uses Gmail's indexed search (X-GM-RAW); the executor's IMAP SUBJECT scan of All Mail took ~6 minutes per build."""
    import email
    import email.header
    import executor as ex
    import time as _t
    keys = set()
    # Nov 12 (Peter: "why is the live bets board still missing the plays"). MEASURED: the bets-board
    # job has timeout-minutes: 9 and this step was cancelled at 9m15s on BOTH runs today, which
    # skipped step 10 "Build the board" - so the board was never rebuilt and the plays card was
    # stale from 2026-11-11T22:42Z. The card itself was never the problem; its code never ran.
    #
    # The cost is the loop below: one FETCH (RFC822) per email, the same ~200 serial round trips
    # that cost 611.3s in kalshi_rest_reports. The private store holds the same ledger rows
    # verbatim and answers in ~0.3-0.5s, so it is read FIRST. Gmail stays the fallback, so this can
    # only be faster, never blinder.
    try:
        import registry as _reg
        if _reg.enabled():
            _rows = _reg.rows()
            if _rows:
                _cut = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
                for row in _rows:
                    if str(row.get("decided_utc") or "")[:10] < _cut:
                        continue
                    los = ([row.get("live_order") or {}, row.get("live_rest") or {}]
                           + [x or {} for x in (row.get("live_more") or [])])
                    # Same test as the Gmail path, plus one addition: a WRITE-AHEAD INTENT row
                    # carries status "placed" with order_id "intent-<client_id>" before the venue is
                    # asked, so counting it as a placed bet would tag a play the bot never
                    # transmitted. Intents and voided rows are excluded here.
                    if not row.get("key"):
                        continue
                    if any(lo.get("status") == "placed" and lo.get("order_id")
                           and not lo.get("intent") and not lo.get("voided")
                           for lo in los):
                        keys.add(row["key"])
                        try:
                            key_lane_put(row)
                        except Exception:
                            pass
                IMAP_T["bot keys (private store)"] = 0
                print(f"bot keys: {len(keys)} from the private store ({len(_rows)} ledger rows) - no Gmail scan")
                return keys
    except Exception as _ex2:
        print(f"bot keys: store unreadable ({type(_ex2).__name__}) - falling back to Gmail")
    t0 = _t.time()
    uids = ex.gsearch(M, f'subject:(Bets LIVE) newer_than:{days}d')
    IMAP_T["bot search"] = round(_t.time() - t0)
    t0, n = _t.time(), 0
    for uid in uids:
        u = uid.decode() if isinstance(uid, bytes) else str(uid)
        if u in IMAP_CACHE["b"]:
            keys |= set(IMAP_CACHE["b"][u])
            continue
        n += 1
        got = set()
        typ, d = M.uid("FETCH", uid, "(RFC822)")
        if typ != "OK" or not d or not d[0]:
            continue
        raw = d[0][1]
        subj = str(email.header.make_header(email.header.decode_header(email.message_from_bytes(raw).get("Subject") or "")))
        if not subj.startswith("Bets LIVE:"):
            continue
        txt = ex.body_text(raw)
        i = txt.rfind("LEDGER (machine-readable")
        if i >= 0:
            try:
                rows, _ = json.JSONDecoder().raw_decode(txt[txt.index("[", i):])
            except Exception:
                rows = None
            if rows is None:
                continue   # unreadable ledger: not cached, retried next build
            for row in rows:
                los = [row.get("live_order") or {}, row.get("live_rest") or {}] + [x or {} for x in (row.get("live_more") or [])]
                if row.get("key") and any(lo.get("status") == "placed" and lo.get("order_id") for lo in los):
                    got.add(row["key"])
                    try:   # Nov 11 (Peter): which lane placed it (Phase 1 / Board v3 / R1), shown on the tracker
                        key_lane_put(row)
                    except Exception:
                        pass
        IMAP_CACHE["b"][u] = sorted(got)
        keys |= got
    IMAP_T[f"bot fetch ({n} new of {len(uids)})"] = round(_t.time() - t0)
    return keys


def note_price(bet):
    """American price from a manual note's bet text. Nov 10: only "(-110)" in parentheses used to parse, so a note
    written "Under 230.5 -120" came through with price None, no to_pay, and a WIN graded at profit 0.0 (4 of 17
    Hard Rock / ProphetX notes since Nov 6). Falls back to a bare trailing signed price of 3+ digits, which cannot be
    a line (lines carry a decimal or are 1-2 digits: "-7.5", "+18.5", "-10")."""
    m = re.search(r"\(([+-]\d+)\)", bet or "") or re.search(r"(?<![\d.])([+-]\d{3,})\s*$", bet or "")
    return int(m.group(1)) if m else None


def read_manual_and_bot():
    """Peter's 'Bets manual' notes (Hard Rock etc.) + the bot's own live keys (to tag sources)."""
    import executor as ex
    import time as _t
    man, keys = [], set()

    def _row(d, sent):
        """One manual row from a parsed MANUAL: note. ONE definition, so the store path and the
        Gmail path cannot drift apart in how a note becomes a row."""
        pr = note_price(d.get("bet"))
        stake = num(d.get("stake"))
        est = False
        if not stake and pr:   # Peter's sizing (Oct 20): minus price risks to win $200, plus price risks $200
            stake, est = (round(200 * abs(pr) / 100, 2) if pr < 0 else 200.0), True
        win = (stake * 100 / abs(pr) if pr and pr < 0 else stake * pr / 100 if pr else None) if stake else None
        return {"id": man_id(d.get("book"), d.get("game"), d.get("bet")), "book": d.get("book") or "manual",
                "game": d.get("game") or "", "bet": d.get("bet") or "", "league": (d.get("sport") or "").upper() or None,
                "price": pr, "stake": stake, "to_pay": round(stake + win, 2) if win else None,
                "placed": note_placed(d, sent), "_sent": sent, "_src": str(d.get("source") or ""),
                "source": "Peter (Hard Rock note" + (", est. stake)" if est else ")")}

    # Nov 12 (Peter, "move anything you need away from gmail"). MEASURED: the four venue reads in
    # this step take 5.9s together, and this Gmail scan took the REST of the step's nine-minute
    # budget and was killed - three times - which skipped "Build the board" and left the board 20
    # hours stale. The executor pays the same cost: "read manual notes (Gmail) 73.4s, 73.2%".
    #
    # The private store already mirrors this window, and the mirror's own shadow-compare has been
    # reporting AGREE on three consecutive runs (13 notes, 14 keys, store read 0.33-0.52s against
    # 73-82s on Gmail). So the store is read when it claims the window AND every note carries the
    # sent date the rows need; otherwise Gmail, unchanged.
    #
    # The _sent guard matters: the mirror stored only the raw MANUAL: json until today, so a
    # snapshot written before that change has no date, and `placed` bounds which game a bet can be
    # on. Requiring it on EVERY note means this path engages only once the mirror actually carries
    # it - it sequences itself, and a missing date sends the run back to Gmail rather than quietly
    # dropping the field.
    # Nov 19 (Peter): "Make the private store the sole source for the board's manual notes. Remove
    # the Gmail fallback from the board's production path." There is no Gmail path here any more.
    #
    # What was wrong was not the mirror lying. registry.MANUAL_DAYS is 3 - the window that bounds
    # what the EXECUTOR applies to MANUAL_HELD, where it gates live bets - and this asked that
    # three-day store for ten days of notes. With no manual notes sent in three days the store
    # answered, truthfully, with none; this read that as "unusable" and fell back to an IMAP scan
    # that took 474s of the step's 540s budget. bets-board was killed at the 9-minute timeout on
    # 24 of its last 25 runs, skipping Build the board and the frozen call log every time.
    #
    # The executor now also mirrors the BOARD's own window (registry.MANUAL_BOARD_DAYS) in the same
    # pass, fail-closed: any gap invalidates the claim rather than asserting one. So the question
    # here is only whether that snapshot is readable and claims the window.
    #
    # An EMPTY but claimed window is a real answer meaning "no manual notes in these ten days", and
    # is used as such - manual_board_notes() returns None, never [], when the store cannot be read,
    # so the two are distinguishable. Unreadable or unclaimed is STALE: rows are not invented, and
    # the absence is never reported as zero bets.
    try:
        import registry           # same local-import style bot_keys() uses
        _why = None
        if not registry.enabled():
            _why = "registry disabled"
        elif not registry.manual_board_complete():
            _why = (f"the store does not claim the {registry.MANUAL_BOARD_DAYS}d board window "
                    f"(manual_board_complete False)")
        else:
            _st = registry.manual_board_notes()
            if _st is None:
                _why = "manual_board_notes() returned None (store unreadable)"
            else:
                _undated = sum(1 for n in _st if not str((n or {}).get("_sent") or ""))
                if _undated:
                    _why = f"{_undated} of {len(_st)} note(s) carry no _sent date"
        if _why is None:
            man = [_row(n, n.get("_sent")) for n in _st]
            keys = bot_keys(None, days=2)   # store-first; no IMAP
            IMAP_T["manual (private store)"] = 0
            print(f"manual notes: {len(man)} row(s) from the private store over "
                  f"{registry.MANUAL_BOARD_DAYS}d - no Gmail", flush=True)
            LOG["manual"] = f"ok {len(man)} (store)"
            LOG["manual_source"] = "COMPLETE (store)"
            LOG["bot_keys"] = f"ok {len(keys)}"
            return man, keys
    except Exception as _e:
        _why = f"store read raised ({type(_e).__name__})"

    # No fallback. The board reports the source as unusable and carries on, so Build the board and
    # the frozen call log still run - a missing source must not cost the whole job, and must not be
    # reported as "no manual bets".
    try:
        keys = bot_keys(None, days=2)
    except Exception:
        keys = set()
    IMAP_T["manual (private store)"] = 0
    print(f"manual notes: SOURCE UNAVAILABLE - {_why}. No rows are shown for this source; they are "
          f"UNREAD, not absent. No Gmail read is attempted.", flush=True)
    LOG["manual"] = f"STALE 0 (store unusable: {_why})"
    LOG["manual_source"] = "UNAVAILABLE"
    LOG["bot_keys"] = f"ok {len(keys)}"
    return [], keys


def _retired_gmail_manual_scan():
    """Retired Nov 19. Kept only so the IMAP constants below still have a referent in history;
    nothing calls this, and the board has no Gmail path."""
    t0 = _t.time()
    M = ex.imap_open()
    IMAP_T["login+select"] = round(_t.time() - t0)
    v = _uidvalidity(M)
    if v and IMAP_CACHE.get("v") != v:   # mailbox UIDs renumbered: drop the cache
        IMAP_CACHE.update({"v": v, "b": {}, "m": {}})
    try:
        keys = bot_keys(M, days=2)   # Nov 2 (Peter: tracker too slow): indexed Gmail search, not a 6-minute IMAP scan;
        # older bot bets keep their stored 'bot' tag (see prev source below)
        t0 = _t.time()
        _uids = list(ex.gsearch(M, 'subject:"Bets manual" newer_than:10d'))
        _seen, _stopped = 0, None
        for uid in _uids:
            if _t.time() - t0 > MANUAL_IMAP_BUDGET_S:
                _stopped = _seen
                break
            _seen += 1
            u = uid.decode() if isinstance(uid, bytes) else str(uid)
            if u not in IMAP_CACHE["m"] or not any(x.startswith("@DATE ") for x in IMAP_CACHE["m"][u]):
                typ, data = M.uid("FETCH", uid, "(RFC822)")
                if typ != "OK" or not data or not data[0]:
                    continue
                import email as _em
                import email.utils as _eu
                try:   # Nov 3: when the note was sent = when the bet was placed (bounds which game it can be on)
                    sent = iso(_eu.parsedate_to_datetime(_em.message_from_bytes(data[0][1]).get("Date")).astimezone(timezone.utc))
                except Exception:
                    sent = ""
                IMAP_CACHE["m"][u] = ["@DATE " + (sent or "")] + [ln for ln in ex.body_text(data[0][1]).splitlines() if "MANUAL:" in ln]
            sent = next((x[6:] for x in IMAP_CACHE["m"][u] if x.startswith("@DATE ")), "") or None
            for line in IMAP_CACHE["m"][u]:
                m = re.match(r"\s*MANUAL:\s*(\{.*\})\s*$", line)
                if not m:
                    continue
                try:
                    d = json.loads(m.group(1))
                except Exception:
                    continue
                man.append(_row(d, sent))
        IMAP_T["manual"] = round(_t.time() - t0)
    finally:
        ex.imap_close(M)
    if _stopped is None:
        LOG["manual"] = f"ok {len(man)}"
        LOG["manual_source"] = "COMPLETE"
    else:
        # NOT "zero manual notes" and NOT a complete list: an unknown number were never read.
        # Say so loudly and in the structured log, so nothing downstream can read the short list
        # as "Peter placed fewer bets".
        LOG["manual"] = f"STALE {len(man)} of >= {len(_uids)} note email(s)"
        LOG["manual_source"] = "INCOMPLETE"
        LOG["manual_budget_s"] = MANUAL_IMAP_BUDGET_S
        print(f"manual notes: SOURCE INCOMPLETE - read {_stopped} of {len(_uids)} note email(s) "
              f"before the {MANUAL_IMAP_BUDGET_S:.0f}s budget; the rest are UNREAD, not absent. "
              f"The fetched ones are cached, so the next run resumes where this stopped.",
              flush=True)
    LOG["bot_keys"] = f"ok {len(keys)}"
    return man, keys


# Peter, Nov 2 (via Muse): ntfy alerts he played by hand while testing them count in the ntfy stream, not his own record.
RECLASS = [("2026-10-25", {"bengals", "cincinnati"}), ("2026-10-23", {"mavericks", "pacers", "mavs"}),
           ("2026-10-23", {"clippers"}, "Hard Rock"), ("2026-10-24", {"heat"}), ("2026-10-28", {"rays", "tb"}),
           ("2026-10-28", {"magic", "orlando"}, "Hard Rock")]   # the Clippers and Magic items are Hard Rock add-ons only


def man_id(book, game, bet):
    """Nov 5 (Peter: "says lost 200 was 10", "only 1play"). The manual row id used to be
    sha1 of the WHOLE "MANUAL: {...}" line, so re-sending a note with the stake added hashed
    to a NEW id and created a SECOND row instead of correcting the first - which is precisely
    what the "stake added later" branch in the merge loop was written to do. It could never
    fire, because it needs the ids to match. Keying on book+game+bet makes a re-send the same
    row, so that branch works and no duplicate appears.
    Measured: 5 rows carried an invented stake ("est. stake"), and his real stakes for the two
    NCAAB notes were $10.50 and $10.00 against the $210 / $200 the sizing rule had guessed."""
    def n(s):
        return " ".join((s or "").strip().lower().split())
    return "mn|" + hashlib.sha1("\x1f".join([n(book) or "manual", n(game), n(bet)]).encode()).hexdigest()[:12]


def note_placed(d, sent):
    """Dec 30: when the bet was PLACED. A note re-sent later (Muse's guard re-sends any note older than the store's
    10-day window) carries the original time in "placed"; dating the row by the re-send moved 10 finished bets onto
    the same teams' NEXT game and wiped their grades. The note's own time is used only when it is EARLIER than the
    send time; a missing, unreadable or later one changes nothing. No zone = ET; a bare date = noon ET."""
    t, s = tparse(d.get("placed")), tparse(sent)
    if not t or not s:
        return sent
    if t.tzinfo is None:
        t = t.replace(hour=12 if len(str(d.get("placed")).strip()) <= 10 else t.hour, tzinfo=ET)
    return iso(t.astimezone(timezone.utc)) if t < s else sent


def resent(b):
    """A note that reached us 6 h or more after the bet it describes."""
    t, s = tparse(b.get("placed")), tparse(b.get("_sent"))
    return bool(t and s and s - t >= timedelta(hours=6))


PIN = ("game_start", "teams", "teams_final", "g_state", "g_detail", "status", "score", "expired")


def man_resends(bets, man):
    """Dec 30: re-sent notes only. (1) A re-send that adds the odds to the text ("Over 225.5" -> "Over 225.5 (+100)")
    is the row already on file, not a second bet. (2) A re-send of the BOT's own exchange fill is not Peter's bet - the
    venue's feed already has it. Returns the notes to use; ungraded copies made by earlier builds are removed."""
    out = []
    for b in man:
        if resent(b):
            bare = man_id(b.get("book"), b.get("game"), re.sub(r"\s*\([+-]\d{3,}\)\s*$", "", b.get("bet") or ""))
            if b.get("_src", "").lower().startswith("bot") and b.get("book") in EXCH_BOOKS:
                for k in {b["id"], bare}:
                    if k in bets and not bets[k].get("result"):
                        bets.pop(k)
                continue
            if bare != b["id"] and bare in bets and not bets[bare].get("price"):
                if not (bets.get(b["id"]) or {}).get("result"):
                    bets.pop(b["id"], None)
                b = {**b, "id": bare}
        out.append(b)
    return out


def heal_pins(bets, notes, fetch=None):
    """Dec 30: a re-sent note's row belongs to the first game between its two teams after the bet was placed. A row
    pinned to another game (36 h+ away) is put back on its own and its wrong grade, if any, is dropped so the final
    score below grades it. Each row is checked once (pin_ok); no game found = left alone, three tries. Returns
    (games read, rows moved)."""
    todo = []
    for b in notes:
        r = bets.get(b["id"])
        if r and r.get("league") and r.get("pin_ok") != b["placed"] and (r.get("pin_try") or 0) < 3 and "parlay" not in (b.get("game") or "").lower():
            todo.append((r, b["placed"], tparse(b["placed"])))
    days = collections.defaultdict(set)
    for r, _, t in todo:
        for k in range(9 if r["league"] in ("NFL", "NCAAF") else 3):
            days[r["league"]].add((t.astimezone(ET) + timedelta(days=k)).replace(hour=12, minute=0, second=0, microsecond=0))
    was, games, moved = LOG.get("espn"), [], 0
    for lg, dd in days.items():
        games += (fetch or espn_games)(sorted(x for x in dd if x <= datetime.now(ET) + timedelta(days=1)), leagues=(lg,))
    if was is not None:
        LOG["espn"] = was
    for r, placed, t in todo:
        bt = toks(r.get("game")) - WEAK
        own = [g for g in games if g["league"] == r["league"] and len(g["teams"]) == 2 and tparse(g.get("start"))
               and tparse(g["start"]) >= t - timedelta(hours=8) and all(x["toks"] & bt for x in g["teams"])]
        if not own:
            r["pin_try"] = (r.get("pin_try") or 0) + 1
            continue
        g = min(own, key=lambda x: tparse(x["start"]))
        gs = tparse(r.get("game_start"))
        if not gs or abs((gs - tparse(g["start"])).total_seconds()) > 36 * 3600:
            for f in PIN + (() if r.get("site") else ("result", "profit", "settled", "site")):
                r.pop(f, None)
            r["game_start"] = g["start"]
            moved += 1
        r["placed"], r["pin_ok"] = placed, placed
    return games, moved


def man_collapse(man):
    """Collapse re-sends of the same note within one run. A real stake always beats an invented
    one, and between two real notes the newer wins - so a correction can never be overwritten by
    the older guess, whatever order IMAP hands them to us in."""
    best = {}
    for b in man:
        rank = (0 if ", est. stake)" in (b.get("source") or "") else 1, b.get("_sent") or b.get("placed") or "")
        if best.get(b["id"], ((-1, ""),))[0] < rank:
            best[b["id"]] = (rank, b)
    return [v[1] for v in best.values()]


def man_migrate(bets, man):
    """One-time move of rows written under the OLD line-hash id onto the new book+game+bet id,
    carrying the grade so no settled history is lost and no duplicate survives. Matched on
    content, not on the old hash, so it also rescues rows whose note has aged out of the IMAP
    window. Returns the ids it retired, for the log."""
    retired = []
    for b in man:
        nid = b["id"]
        old = [k for k, v in bets.items()
               if k.startswith("mn|") and k != nid
               and man_id(v.get("book"), v.get("game"), v.get("bet")) == nid]
        if not old:
            continue
        # keep the richest row: a graded one first, then the earliest seen
        keep = max(old, key=lambda k: (bool(bets[k].get("result")), bets[k].get("first_seen") or ""))
        if nid not in bets:
            bets[nid] = bets.pop(keep)
        else:
            bets.pop(keep, None)
        for k in old:
            if k in bets:
                bets.pop(k, None)
                retired.append(k)
        retired.append(keep)
    return [k for k in dict.fromkeys(retired) if k not in bets]


def reclass(b):
    t0 = tparse(b.get("game_start")) or tparse(b.get("settled"))
    if not t0:
        return False
    d = t0.astimezone(ET).strftime("%Y-%m-%d")
    words = set(WORDS.findall(f"{b.get('game')} {b.get('bet')}".lower()))
    return any(d == r[0] and (r[1] & words) and (len(r) < 3 or b.get("book") == r[2]) for r in RECLASS)


def ledger_attribution(bets, loader=None):
    """Stamp source='bot' on every tracker row the LEDGER proves is a bot fill. Returns a log line.

    Mutates `bets` in place and returns a counts-only string. `loader` is for tests; production passes
    nothing and the live_ledger module is used.

    FAIL CLOSED: no ledger, no passphrase, or any error re-attributes NOTHING. An unreadable authority must
    never move a row between the manual and bot records in either direction, and a row the ledger does not
    place keeps exactly the tag it had (Peter, 16 Nov: unresolved ownership stays separate, never assumed).
    """
    try:
        if loader is None:
            import live_ledger as ll      # local import: live_ledger imports tracker_build
            loader = ll
        src = loader.load()
        if not src:
            return "UNAVAILABLE (no TRACKER_PASSPHRASE or ledger unreadable) - tags unchanged"
        acct = loader.account(src[0], bets, src[2], loader.feed_alerts())
        proven = {i: l for i, l in (loader.lane_of_rows(acct) or {}).items()
                  if l and str(l).strip().lower() not in ("none", "")}
        moved = 0
        for rid, lane in proven.items():
            row = bets.get(rid)
            if not row or row.get("source") == "bot":
                continue
            row["source"] = "bot"
            row.setdefault("lane", lane)
            row["src_fix"] = "ledger order id"      # why this row changed hands, for the audit
            moved += 1
        return f"ok {len(proven)} row(s) proven bot by order id; {moved} re-attributed from manual this build"
    except Exception as e:
        return f"UNAVAILABLE ({type(e).__name__}) - tags unchanged"


def novig_main(b):
    """Dec 18: a Novig fill from Peter's MAIN wallet (the bot's are in its sub-wallet)."""
    return b.get("book") == "Novig" and b.get("wallet") == "main"


def bot_match(b, keys):
    pb = parse_bet(b.get("bet"), b.get("flip"))
    bw = (b.get("bet") or "").strip().upper()
    if not pb and bw in ("UNDER", "OVER", "NOT UNDER", "NOT OVER"):   # PM US labels a total side without its number
        side = bw.split()[-1]
        if bw.startswith("NOT "):
            side = "UNDER" if side == "OVER" else "OVER"
        pb = ("total", side, None)
    bt = toks(b.get("game"))
    bare = bool(re.fullmatch(r"\s*[+-]\d+(?:\.\d+)?\s*", b.get("bet") or ""))   # Nov 2: PM US labels a spread by its number only ("-3.50")
    for k in keys:
        sp, game, market, side = (k.split("|") + [None] * 4)[:4]
        if not game or len(toks(game) & bt) < 2 and not (toks(game) & toks(b.get("bet"))):
            continue
        if bare and market == "side" and len(toks(game) & bt) >= 2:
            return True
        if pb and pb[0] == "total" and market == "total" and side == pb[1]:
            return True
        if pb and pb[0] in ("spread", "ml") and market == "side" and (toks(side) & toks(pb[1])):
            return True
    return False


# ------------------------------------------------------------------ page
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#121614"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>Bet Tracker</title><meta name="robots" content="noindex">
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Oswald:wght@500;600&family=Inter:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root{--bg:#0f1311;--card:#171c1a;--line:#2a312e;--fg:#eef1ef;--muted:#8b958f;--win:#4ade80;--loss:#f87171;--winbg:#14301f;--lossbg:#3a1a1a;--live:#f87171}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.4 Inter,-apple-system,system-ui,sans-serif}
.wrap{max-width:560px;margin:0 auto;padding:16px 16px 40px}.cond{font-family:Oswald,Impact,sans-serif;text-transform:uppercase;letter-spacing:.02em}
h1{font:600 26px Oswald,sans-serif;margin:4px 0 2px;text-transform:uppercase}.sub{color:var(--muted);font-size:12px;margin:0 0 14px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:18px}.tile{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:10px;min-width:0}
.tile .l{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.06em}.tile .n{font:600 clamp(16px,5vw,24px) Oswald,sans-serif;margin-top:2px;white-space:nowrap}
h2{font:600 22px Oswald,sans-serif;text-transform:uppercase;margin:22px 0 10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:14px 16px;margin-bottom:12px}
.card.win{border-color:var(--win);box-shadow:inset 5px 0 0 var(--win)}.card.loss{border-color:var(--loss);box-shadow:inset 5px 0 0 var(--loss)}
.hdr{display:flex;justify-content:space-between;gap:8px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:600}
.hdr .s.win{color:var(--win)}.hdr .s.loss{color:var(--loss)}.hdr .s.live{color:var(--live)}.dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--live);margin-right:5px;vertical-align:1px}
.banner{display:flex;justify-content:space-between;align-items:center;border-radius:10px;padding:8px 12px;margin-top:10px;font:600 22px Oswald,sans-serif;text-transform:uppercase}
.banner.win{background:var(--winbg);color:var(--win)}.banner.loss{background:var(--lossbg);color:var(--loss)}.banner.push{background:#222;color:var(--muted)}
.banner .c{display:inline-block;width:14px;height:14px;border-radius:50%;background:currentColor;margin-right:8px}
.team{display:flex;justify-content:space-between;align-items:baseline;margin-top:8px;font:500 20px Oswald,sans-serif;text-transform:uppercase}
.team b{font:600 28px Oswald,sans-serif}.team.lead{color:var(--fg)}.team.trail{color:#cfd6d2}
hr{border:0;border-top:1px solid var(--line);margin:12px 0 10px}
.betl{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 12px}.betl .b{font:600 24px Oswald,sans-serif;text-transform:uppercase}
.betl .p{font:500 18px Oswald,sans-serif}.betl .m{color:var(--muted)}.betl .bk{color:var(--muted);font-size:12px;letter-spacing:.08em;text-transform:uppercase;font-weight:600}
.pill{display:inline-block;margin-top:8px;border-radius:8px;padding:4px 10px;font:600 15px Oswald,sans-serif;text-transform:uppercase;letter-spacing:.04em}
.pill.win{background:var(--winbg);color:var(--win)}.pill.loss{background:var(--lossbg);color:var(--loss)}.pill.neu{background:#232a27;color:var(--muted)}
.note{color:var(--muted);font-size:13px;margin-top:8px}
.lock{max-width:340px;margin:22vh auto;text-align:center}.lock input{font:inherit;padding:12px;width:100%;border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--fg)}
.lock button{margin-top:10px;font:600 16px Oswald,sans-serif;text-transform:uppercase;padding:12px;border-radius:10px;border:0;background:var(--win);color:#08210f;width:100%}
.err{color:var(--loss);font-size:13px;margin-top:8px;min-height:1em}
.top1{display:flex;justify-content:space-between;align-items:center;gap:10px}
.rf{font:600 14px Oswald,sans-serif;text-transform:uppercase;letter-spacing:.04em;padding:9px 14px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--fg);cursor:pointer}
.rf:active{opacity:.6}.rf.busy{opacity:.5}
/* compact (Nov 1, Peter: less scrolling) */
.wrap{padding:12px 12px 32px}h1{font-size:22px}.sub{margin-bottom:10px}.rf{padding:6px 10px;font-size:13px}
.tiles{margin-bottom:12px;gap:6px}.tile{padding:7px 9px;border-radius:12px}.tile .n{font-size:clamp(15px,4.6vw,20px)}.tile .r{color:var(--muted);font-size:11px}
h2{font-size:17px;margin:14px 0 6px}.card{padding:10px 12px;border-radius:14px;margin-bottom:8px}
.team{margin-top:3px;font-size:16px}.team b{font-size:19px}hr{margin:7px 0 6px}
.betl{gap:2px 10px}.betl .b{font-size:18px}.betl .p{font-size:15px}.betl .m{font-size:13px}.pill{margin-top:6px;font-size:13px;padding:3px 8px}.note{font-size:12px;margin-top:5px}
.day{display:flex;justify-content:space-between;color:var(--muted);font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:.06em;margin:10px 2px 4px}
.row{display:flex;justify-content:space-between;align-items:center;gap:10px;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:7px 10px;margin-bottom:5px}
.row.win{box-shadow:inset 4px 0 0 var(--win)}.row.loss{box-shadow:inset 4px 0 0 var(--loss)}
.row .l1{font:600 15px Oswald,sans-serif;text-transform:uppercase}.row .l1 span{color:var(--muted);font:500 13px Inter,sans-serif;text-transform:none}
.row .l2{color:var(--muted);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.row>div:first-child{min-width:0}
.row .amt{font:600 17px Oswald,sans-serif;white-space:nowrap}.row.win .amt{color:var(--win)}.row.loss .amt{color:var(--loss)}
.box{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:10px;margin-bottom:10px}
.seg.two{grid-template-columns:repeat(2,1fr)}.box.vt{padding:8px}
.seg{display:grid;grid-template-columns:repeat(3,1fr);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.seg button{font:500 14px Inter,sans-serif;padding:8px 0;background:none;border:0;color:var(--muted)}.seg button.on{background:#222a27;color:var(--fg);font-weight:600}
.sum{color:var(--muted);font-size:13px;margin:8px 2px}.sum b{color:var(--fg)}
.kpi{display:grid;grid-template-columns:repeat(3,1fr);text-align:center;gap:6px}.kpi .v{font:600 20px Oswald,sans-serif}.kpi .k{color:var(--muted);font-size:12px}
.calh{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px}.calh button{background:none;border:0;color:var(--fg);font-size:20px;padding:2px 10px}
.calh .mo{font:600 17px Oswald,sans-serif}.calh .mp{font:600 15px Oswald,sans-serif}
.cal{display:grid;grid-template-columns:repeat(7,1fr);gap:3px;text-align:center}.cal .dn{color:var(--muted);font-size:11px;padding:2px 0}
.cal .c{border-radius:8px;padding:4px 0;min-height:40px;border:1px solid transparent;cursor:pointer}.cal .c .n{font-size:13px}.cal .c .p{font:600 11px Oswald,sans-serif}
.cal .c.pos{background:var(--winbg)}.cal .c.neg{background:var(--lossbg)}.cal .c.sel{border-color:#60a5fa}.cal .c.today .n{font-weight:700;text-decoration:underline}
.cal .c .p.pos{color:var(--win)}.cal .c .p.neg{color:var(--loss)}.cal .c .p.open{color:#60a5fa}
/* Nov 3 (Peter): look more like OddsJam - solid calendar tiles, Settled/Live/Upcoming tabs, bet rows with result badge */
.calh .mo{font:600 22px Oswald,sans-serif;margin:0 6px}.calh .mp{font:600 20px Oswald,sans-serif}.calh .mp small{color:var(--muted);font:500 13px Inter,sans-serif;margin-left:4px}
.cal{gap:5px}.cal .dn{font-size:12px;font-weight:600;padding:4px 0}
.cal .c{min-height:50px;border-radius:9px;padding:5px 0;border:1px solid transparent;background:none}
.cal .c .n{font:500 14px Inter,sans-serif}.cal .c .p{font:700 13px Inter,sans-serif;letter-spacing:-.02em}
.cal .c.pos{background:#3f6b2a;border-color:#5f9a3e}.cal .c.neg{background:#7a1c1c;border-color:#a83232}
.cal .c.pos .n,.cal .c.neg .n,.cal .c.pos .p,.cal .c.neg .p{color:#fff}.cal .c.open{border-color:#60a5fa}
.cal .c.sel{outline:2px solid #60a5fa;outline-offset:1px}.cal .c.empty{background:none;border-color:transparent}
.tw{overflow-x:auto;margin:6px 0 14px}table.led{border-collapse:collapse;width:100%;font:13px Inter,sans-serif;white-space:nowrap}table.led th{text-align:left;font-weight:600;color:var(--muted);padding:6px 10px;border-bottom:1px solid var(--line)}table.led td{padding:6px 10px;border-bottom:1px solid var(--line)}table.led td.n{text-align:right;font-variant-numeric:tabular-nums}table.led td.gm2{max-width:260px;overflow:hidden;text-overflow:ellipsis}table.led td.st{font-weight:600}table.led .win{color:var(--win)}table.led .loss{color:var(--loss)}.day.tot{font-weight:600}
.tabs{display:grid;grid-template-columns:repeat(3,1fr);border:1px solid var(--line);border-radius:10px;overflow:hidden;margin-bottom:10px}
.tabs button{font:500 15px Inter,sans-serif;padding:9px 0;background:none;border:0;color:var(--muted)}.tabs button.on{background:#222a27;color:var(--fg);font-weight:600}
.tk{display:grid;grid-template-columns:repeat(3,1fr);text-align:center;margin:4px 0 10px}.tk .v{font:600 26px Oswald,sans-serif}.tk .k{color:var(--muted);font-size:13px}
.bl{border-top:1px solid var(--line);padding:12px 2px}.bl:first-of-type{border-top:0}
.bl .t1{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}.bl .nm{font:600 16px Inter,sans-serif}.bl .ty{color:var(--muted);font-size:14px;margin-top:1px}
.bl .pf{text-align:right;white-space:nowrap}.bl .pf .k{color:var(--muted);font-size:13px}.bl .pf .v{font:700 19px Inter,sans-serif}
.bl .mk{font:600 15px Inter,sans-serif;margin-top:10px}.bl .gm{color:#cfd6d2;font-size:13px}
.bl .t3{display:flex;justify-content:space-between;align-items:center;margin-top:6px}.bl .sc{font:500 15px Inter,sans-serif}
.badge{display:inline-block;margin-left:8px;padding:1px 7px;border-radius:5px;font:700 13px Inter,sans-serif;letter-spacing:.03em;border:1px solid}
.badge.win{color:#86efac;background:#14301f;border-color:#2f6b45}.badge.loss{color:#fca5a5;background:#3a1a1a;border-color:#7a2a2a}.badge.push{color:var(--muted);border-color:var(--line)}
.bl .od{font:500 14px Inter,sans-serif;color:#cfd6d2;display:flex;align-items:center;gap:6px}.bk1{display:inline-flex;align-items:center;justify-content:center;width:22px;height:22px;border-radius:6px;background:#eef1ef;color:#0f1311;font:700 12px Inter,sans-serif}
.bar{position:relative;height:8px;border-radius:4px;background:#2a312e;margin:12px 34px 4px 0}.bar i{position:absolute;left:0;top:0;bottom:0;border-radius:4px}.bar i.win{background:var(--win)}.bar i.loss{background:#e5483b}
.bar b{position:absolute;top:50%;transform:translate(-50%,-50%);font:600 12px Inter,sans-serif;background:var(--card);border:2px solid currentColor;border-radius:10px;padding:1px 6px}.bar u{position:absolute;top:-3px;bottom:-3px;width:2px;background:#cfd6d2}
</style></head><body><div class="wrap" id="app"><div class="lock"><h1>Bet Tracker</h1><p class="sub">Private. Enter your passphrase.</p>
<form id="f"><input id="p" type="password" autocomplete="current-password" placeholder="Passphrase"><button>Unlock</button></form><div class="err" id="e"></div></div></div>
<script>
let BLOB=__BLOB__;let PASS=null;
const b64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
async function unlock(pass){const k=await crypto.subtle.importKey('raw',new TextEncoder().encode(pass),'PBKDF2',false,['deriveKey']);
const key=await crypto.subtle.deriveKey({name:'PBKDF2',salt:b64(BLOB.s),iterations:BLOB.n,hash:'SHA-256'},k,{name:'AES-GCM',length:256},false,['decrypt']);
const pt=await crypto.subtle.decrypt({name:'AES-GCM',iv:b64(BLOB.i)},key,b64(BLOB.c));return JSON.parse(new TextDecoder().decode(pt));}
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const $=v=>v==null?'—':(v<0?'-$':'$')+Math.abs(v).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});
const sg=v=>v==null?'—':(v>0?'+':v<0?'':'')+$(v);const pr=p=>p==null?'':(p>0?'+'+p:String(p));
const src=b=>b.source==='bot'?('Bot'+(b.lane?' · '+b.lane:'')+' fill'):(b.source==='ntfy (Peter manual)'?'ntfy (manual)':(b.source==='Street Value'?'Street Value':'Peter'));   // Nov 11 (Peter): wants the detail, not only Bot/Peter
function teams(b){if(b.teams&&b.teams.length===2){const [a,h]=b.teams;const live=b.g_state==='in'||b.g_state==='post';
return b.teams.map((t,i)=>{const o=b.teams[1-i];const cl=live?(t.score>=o.score?'lead':'trail'):'';return `<div class="team ${cl}"><span>${esc(t.name)}</span><b>${live?t.score:'—'}</b></div>`}).join('');}
const g=String(b.game||'').split(/\\s+(?:@|at|vs\\.?)\\s+/i);return g.length===2?g.map(n=>`<div class="team"><span>${esc(n)}</span><b>—</b></div>`).join(''):`<div class="team"><span>${esc(b.game||'')}</span></div>`;}
function card(b,kind){const res=b.result;const cls=res==='W'?'win':res==='L'?'loss':'';
let st;if(kind==='settled')st=`<span class="s ${cls}">Final · ${res==='W'?'Won':res==='L'?'Lost':'Push'}</span>`;
else if(kind==='live')st=`<span class="s live"><i class="dot"></i>Live · ${esc(b.g_detail||'')}</span>`;else st=`<span class="s">${esc(b.when||'')}</span>`;
const banner=kind==='settled'?`<div class="banner ${res==='W'?'win':res==='L'?'loss':'push'}"><span><i class="c"></i>${res==='W'?'Won':res==='L'?'Lost':'Push'}</span><span>${sg(b.profit)}</span></div>`:'';
const s=b.status||'';const good=/COVERING|HOLDING$|WINNING/.test(s),bad=/BEHIND|NOT HOLDING|LOSING/.test(s);
const pill=kind==='settled'?`<span class="pill ${cls||'neu'}">${res==='W'?'Won':res==='L'?'Lost':'Push'} ${sg(b.profit)}</span>`:(s?`<span class="pill ${bad?'loss':good?'win':'neu'}">${esc(s)}</span>`:'');
const notes=[b.site===false?'graded from the final score':'',/est\\./.test(b.source||'')?'stake estimated (log it to make it exact)':''].filter(Boolean).join(' · ');
return `<div class="card ${kind==='settled'?cls:''}"><div class="hdr"><span>${esc(b.league||'')}${b.league?' · ':''}${esc(src(b))}</span>${st}</div>${banner}${teams(b)}<hr>
<div class="betl"><span class="b">${esc(b.bet)}</span><span class="p">${pr(b.price)}</span><span class="m">${$(b.stake)} → ${b.to_pay?$(b.to_pay):'—'}</span><span class="bk">${esc(b.book)}</span></div>
${pill}${notes?`<div class="note">${esc(notes)}</div>`:''}</div>`;}
let DATA=null;function render(d){DATA=d;const t=d.tiles;const tile=(l,v,r)=>`<div class="tile"><div class="l">${l}</div><div class="n" style="color:${v>0?'var(--win)':v<0?'var(--loss)':'var(--fg)'}">${sg(v)}</div>${r?`<div class="r">${r}</div>`:''}</div>`;
const sec=(h,a,k)=>a.length?`<h2>${h}</h2>`+a.map(b=>card(b,k)).join(''):'';
const mkOf=b=>{const t=String(b.bet||'');return /^(over|under|not over|not under)/i.test(t)?'Total Points':(/\\bml\\b|moneyline|to win/i.test(t)?'Moneyline':(/[+-]\\d/.test(t)?'Point Spread':''));};
const k1=v=>{const a=Math.abs(v);return (v<0?'-$':'$')+(a>=1000?(a/1000).toFixed(1).replace(/\\.0$/,'')+'k':Math.round(a).toLocaleString());};
const rowOf=b=>{const r=b.result,c=r==='W'?'win':r==='L'?'loss':'push';const tm=b.teams&&b.teams.length===2?b.teams:null;
const gm=tm?`${tm[0].name} vs ${tm[1].name}`:(b.game||'');const sc=tm?`${tm[0].score}-${tm[1].score}`:'';
let bar='';const mk=mkOf(b);const lm=String(b.bet||'').match(/(\\d+(?:\\.\\d+)?)/);
if(mk==='Total Points'&&tm&&lm){const tot=tm[0].score+tm[1].score,ln=parseFloat(lm[1]),mx=Math.max(tot,ln)*1.15||1;
bar=`<div class="bar" style="color:${r==='W'?'var(--win)':'#e5483b'}"><i class="${c}" style="width:${Math.min(100,tot/mx*100)}%"></i><u style="left:${ln/mx*100}%"></u><b style="left:${Math.min(100,tot/mx*100)}%">${tot}</b></div>`;}
return `<div class="bl"><div class="t1"><div><div class="nm">${esc(b.bet)}</div><div class="ty">${esc(src(b))}</div></div>
<div class="pf"><div class="k">Profit</div><div class="v" style="color:${r==='W'?'var(--win)':r==='L'?'var(--loss)':'var(--fg)'}">${$(b.profit||0)}</div></div></div>
${mk?`<div class="mk">${mk}</div>`:''}<div class="gm">${esc(gm)}</div>
<div class="t3"><div class="sc">${esc(sc)}<span class="badge ${c}">${r==='W'?'WON':r==='L'?'LOST':'PUSH'}</span></div>
<div class="od">${pr(b.price)}<span class="bk1" title="${esc(b.book)}">${esc(String(b.book||'?').charAt(0))}</span></div></div>${bar}</div>`;};
const dkey=b=>{const x=new Date(b.game_start||b.settled||0);return isNaN(x)?'Earlier':x.toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric',timeZone:'America/New_York'});};
const settledHTML=a=>{if(!a.length)return '';const g={};a.forEach(b=>{(g[dkey(b)]=g[dkey(b)]||[]).push(b)});
return '<h2>Settled</h2>'+Object.entries(g).map(([k,l])=>{const tot=l.reduce((s,b)=>s+(b.profit||0),0);const _r=recordOf(l),w=_r.w,lo=_r.l;
return `<div class="day"><span>${esc(k)} · ${w}-${lo}</span><span style="color:${tot>0?'var(--win)':tot<0?'var(--loss)':'var(--muted)'}">${sg(Math.round(tot*100)/100)}</span></div>`+l.map(rowOf).join('')}).join('');};
const wl=a=>{const r=recordOf(a);return r.w+r.l+r.p?`${r.w}-${r.l}`+(r.p?`-${r.p}`:''):'';};   /* Nov 16: games 1x, same as the ledger - two record systems on one page is worse than either */
const today=new Date().toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric',timeZone:'America/New_York'});
const ymd=x=>{const s=x.game_start||(x.result?x.settled:null);if(!s)return null;return new Date(s).toLocaleDateString('en-CA',{timeZone:'America/New_York'});};
const ALL=(d.all||[]);const byDay={};ALL.forEach(b=>{const k=ymd(b);if(k)(byDay[k]=byDay[k]||[]).push(b)});const tk=b=>b.game_start||b.placed||b.settled||'';Object.values(byDay).forEach(l=>l.sort((x,y)=>tk(x).localeCompare(tk(y))));
const todayK=new Date().toLocaleDateString('en-CA',{timeZone:'America/New_York'});
window.SEL=window.SEL||todayK;window.CALM=window.CALM||todayK.slice(0,7);
const shift=(k,n)=>{const x=new Date(k+'T12:00:00');x.setDate(x.getDate()+n);return x.toLocaleDateString('en-CA');};
const dayStats=k=>{const l=byDay[k]||[];const s=l.filter(b=>b.result),o=l.filter(b=>!b.result&&b.open&&!s.some(x=>x.book===b.book&&x.bet===b.bet&&x.game_start===b.game_start));
const isUp=b=>b.g_state==='pre'||(!b.g_state&&b.game_start&&new Date(b.game_start)>new Date());
return {l,s,o,live:o.filter(b=>!isUp(b)).length,up:o.filter(isUp).length,
pnl:s.reduce((a,b)=>a+(b.profit||0),0),risk:o.reduce((a,b)=>a+(b.stake||0),0),max:o.reduce((a,b)=>a+((b.to_pay||0)-(b.stake||0)),0)};};
const fmt0=v=>(v<0?'-$':'$')+Math.abs(Math.round(v)).toLocaleString();
const dayBox=()=>{const k=window.SEL,st=dayStats(k);const lab=new Date(k+'T12:00:00').toLocaleDateString('en-US',{weekday:'long',month:'short',day:'numeric'});
const segb=(n,txt)=>`<button class="${shift(todayK,n)===k?'on':''}" onclick="SEL='${shift(todayK,n)}';CALM=SEL.slice(0,7);render(DATA)">${txt}</button>`;
return `<div class="box"><div class="seg">${segb(-1,'Yesterday')}${segb(0,'Today')}${segb(1,'Tomorrow')}</div>
<div class="sum">${esc(lab)}: <b>${st.s.length}</b> settled, <b>${st.live}</b> live, <b>${st.up}</b> upcoming</div>
<div class="kpi"><div><div class="v" style="color:${st.pnl>0?'var(--win)':st.pnl<0?'var(--loss)':'var(--fg)'}">${sg(Math.round(st.pnl*100)/100)}</div><div class="k">Settled</div></div>
<div><div class="v">${$(st.risk)}</div><div class="k">At risk</div></div><div><div class="v">${$(st.max)}</div><div class="k">Max profit</div></div></div></div>`;};
const calBox=()=>{const [Y,M]=window.CALM.split('-').map(Number);const first=new Date(Y,M-1,1),days=new Date(Y,M,0).getDate();
let mp=0;Object.entries(byDay).forEach(([k,l])=>{if(k.startsWith(window.CALM))mp+=l.reduce((a,b)=>a+(b.result?(b.profit||0):0),0)});
let cells='';for(let i=0;i<first.getDay();i++)cells+='<div class="c empty"></div>';
for(let dd=1;dd<=days;dd++){const k=`${window.CALM}-${String(dd).padStart(2,'0')}`;const st=dayStats(k);let p='',cl='';
if(st.s.length){cl=st.pnl>0?'pos':st.pnl<0?'neg':'';p=`<div class="p">${k1(st.pnl)}</div>`;}else if(st.o.length){cl='open';p=`<div class="p open">${k1(st.risk)}</div>`;}
cells+=`<div class="c ${cl} ${k===window.SEL?'sel':''} ${k===todayK?'today':''}" onclick="SEL='${k}';render(DATA)"><div class="n">${dd}</div>${p}</div>`;}
const mv=n=>{const x=new Date(Y,M-1+n,1);return `${x.getFullYear()}-${String(x.getMonth()+1).padStart(2,'0')}`;};
return `<div class="box"><div class="calh"><div><button onclick="CALM='${mv(-1)}';render(DATA)">‹</button><span class="mo">${first.toLocaleDateString('en-US',{month:'short',year:'numeric'})}</span><button onclick="CALM='${mv(1)}';render(DATA)">›</button></div>
<div class="mp" style="color:${mp>0?'var(--win)':mp<0?'var(--loss)':'var(--fg)'}">${sg(Math.round(mp*100)/100)}<small>Profit</small></div></div>
<div class="cal">${['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].map(x=>`<div class="dn">${x}</div>`).join('')}${cells}</div></div>`;};
const dayList=()=>{const st=dayStats(window.SEL);const isUp=b=>b.g_state==='pre'||(!b.g_state&&b.game_start&&new Date(b.game_start)>new Date());const live=st.o.filter(b=>!isUp(b)),up=st.o.filter(isUp);
if(!st.l.length)return '<p class="sub">No bets this day.</p>';
let T=window.TAB;if(!T||(T==='live'&&!live.length&&(st.s.length||up.length))||(T==='settled'&&!st.s.length)||(T==='up'&&!up.length))T=live.length?'live':(st.s.length?'settled':'up');window.TAB=T;
const tb=(k,n,txt)=>`<button class="${T===k?'on':''}" onclick="TAB='${k}';render(DATA)">${n} ${txt}</button>`;
const list=T==='settled'?st.s:(T==='live'?live:up);const risk=list.filter(b=>!b.result).reduce((a,b)=>a+(b.stake||0),0);
const pnl=T==='settled'?st.pnl:list.reduce((a,b)=>a+((b.to_pay||0)-(b.stake||0)),0);
return `<div class="box"><div class="tabs">${tb('settled',st.s.length,'Settled')}${tb('live',live.length,'Live')}${tb('up',up.length,'Upcoming')}</div>
<div class="tk"><div><div class="v">${list.length}</div><div class="k">Bets</div></div><div><div class="v">${$(risk)}</div><div class="k">At Risk</div></div>
<div><div class="v" style="color:${T!=='settled'?'var(--fg)':pnl>0?'var(--win)':pnl<0?'var(--loss)':'var(--fg)'}">${sg(Math.round(pnl*100)/100)}</div><div class="k">${T==='settled'?'Profit':'Max Profit'}</div></div></div>
${T==='settled'?list.map(rowOf).join(''):'</div>'+list.map(b=>card(b,T==='live'?'live':'up')).join('')+'<div>'}</div>`;};

/* Nov 16 (Peter, via the Live Bet Tracker spec): the 13-column ledger, the spec's source tags,
   PENDING/WON/LOST/PUSH, per-day W-L and P&L that tie to their own rows, week and overall lines,
   and ranked by-source / by-book summaries. Dollars are site figures and are never merged; only
   the W-L COUNT folds split fills and same-game/same-side wagers into one game (Peter Nov 12,
   "All games count 1x"). A zero-fill or refused order is not a row - rows come from the ledger,
   which only holds fills. */
const TAGS={'lane 1':'Bot - Lane 1','lane1':'Bot - Lane 1','r1':'Bot - R1','board':'Bot - Board v4',
            'board v3':'Bot - Board v4','bets board':'Bot - Board v4','street value':'Street Value',
            'street value cfb':'Street Value','oddsjam':'OddsJam','claude':'Claude'};
const tagOf=b=>{const ln=String(b.lane||'').toLowerCase().trim(),sc=String(b.source||'').toLowerCase().trim();
  if(TAGS[ln])return TAGS[ln];if(TAGS[sc])return TAGS[sc];
  if(sc.indexOf('street value')>=0)return 'Street Value';
  if(sc.indexOf('board')>=0)return 'Bot - Board v4';
  if(sc.indexOf('bot')>=0||sc.indexOf('ntfy')>=0)return ln?('Bot - '+b.lane):'Bot - Lane 1';
  return 'Peter';};
const statOf=b=>b.result==='W'?'WON':b.result==='L'?'LOST':b.result==='P'?'PUSH':b.expired?'UNGRADED':'PENDING';
const finalOf=b=>{const t=b.teams;return (t&&t.length===2&&t[0].score!=null&&b.result)?`${t[0].score}-${t[1].score}`:'';};
const etd=v=>{if(!v)return '';const x=new Date(v);return isNaN(x)?'':x.toLocaleString('en-US',{month:'short',day:'numeric',timeZone:'America/New_York'});};
/* one game = same game + same side; price and book are deliberately NOT in the key, so split
   fills across books collapse to a single counted game */
const gkey=b=>(String(b.game||'')+'|'+String(b.bet||'').toLowerCase().replace(/[-+]?\\d+(\\.\\d+)?\\s*$/,'')).trim();
const recordOf=list=>{const g={};list.forEach(b=>{if(!b.result)return;const k=gkey(b);g[k]=(g[k]||0)+(b.profit||0);});
  let w=0,l=0,p=0;Object.values(g).forEach(v=>{if(v>0.004)w++;else if(v<-0.004)l++;else p++;});
  return {w:w,l:l,p:p,games:Object.keys(g).length};};
const money=list=>list.reduce((a,b)=>a+(b.profit||0),0);
const COLS=['Date Placed','Event Date (ET)','Sport','Game','Bet','Book','Price','Stake','To Pay','Source','Status','Final','Profit (site)'];
const trOf=b=>{const st=statOf(b),c=st==='WON'?'win':st==='LOST'?'loss':'';
  return `<tr><td>${esc(etd(b.placed||b.first_seen))}</td><td>${esc(etd(b.game_start))}</td><td>${esc(b.sport||b.lg||'')}</td>
<td class="gm2">${esc(b.game||'')}</td><td>${esc(b.bet||'')}</td><td>${esc(b.book||'')}</td><td>${esc(pr(b.price))}</td>
<td class="n">${$(b.stake)}</td><td class="n">${$(b.to_pay)}</td><td>${esc(tagOf(b))}</td>
<td class="st ${c}">${st}</td><td>${esc(finalOf(b))}</td>
<td class="n ${c}">${b.result?sg(Math.round((b.profit||0)*100)/100):'—'}</td></tr>`;};
const tableOf=rows=>`<div class="tw"><table class="led"><thead><tr>${COLS.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
const dayLabel=k=>new Date(k+'T12:00:00').toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric'});
const rankBy=(list,f,label)=>{const g={};list.forEach(b=>{if(!b.result)return;const k=f(b)||'?';(g[k]=g[k]||[]).push(b);});
  const rows=Object.entries(g).map(([k,l])=>{const r=recordOf(l);return {k:k,p:money(l),w:r.w,l:r.l,ps:r.p};})
    .sort((a,b)=>b.p-a.p);
  return rows.length?`<h2>${label}</h2><div class="tw"><table class="led"><thead><tr><th>${label}</th><th>W-L</th><th>Profit</th></tr></thead><tbody>`+
    rows.map(r=>`<tr><td>${esc(r.k)}</td><td>${r.w}-${r.l}${r.ps?'-'+r.ps:''}</td><td class="n ${r.p>0?'win':r.p<0?'loss':''}">${sg(Math.round(r.p*100)/100)}</td></tr>`).join('')+
    '</tbody></table></div>':'';};
/* Nov 16 (Peter): by month, by book. The tracker's own figures are encrypted, so a monthly
   by-book number could only be read off this page - it was being retyped by hand into a sheet
   that then marked it authoritative. Reading it here removes the retyping step. Months newest
   first; books ranked by profit within each month; W-L counts games 1x like every other record,
   dollars never merge. */
const monKey=b=>{const k=ymd(b);return k?k.slice(0,7):null;};
const monName=m=>{const [y,mm]=m.split('-');return new Date(Number(y),Number(mm)-1,1).toLocaleDateString('en-US',{month:'long',year:'numeric'});};
function monthBookHTML(){
  const set=(DATA.all||[]).filter(b=>b.result&&monKey(b));
  if(!set.length)return '';
  const by={};set.forEach(b=>{(by[monKey(b)]=by[monKey(b)]||[]).push(b);});
  return '<h2>By month, by book</h2>'+Object.keys(by).sort().reverse().map(m=>{
    const l=by[m],mr=recordOf(l),mp=money(l);
    const bk={};l.forEach(b=>{const k=b.book||'?';(bk[k]=bk[k]||[]).push(b);});
    const rows=Object.entries(bk).map(([k,v])=>({k:k,r:recordOf(v),p:money(v)})).sort((a,b)=>b.p-a.p);
    return `<div class="day tot"><span>${esc(monName(m))} \u00b7 ${mr.w}-${mr.l}${mr.p?'-'+mr.p:''} (${mr.games} games)</span>`+
           `<span class="${mp>0?'win':mp<0?'loss':''}">${sg(Math.round(mp*100)/100)}</span></div>`+
           '<div class="tw"><table class="led"><thead><tr><th>Book</th><th>W-L</th><th>Bets</th><th>Profit</th></tr></thead><tbody>'+
           rows.map(r=>`<tr><td>${esc(r.k)}</td><td>${r.r.w}-${r.r.l}${r.r.p?'-'+r.r.p:''}</td><td class="n">${bk[r.k].length}</td>`+
             `<td class="n ${r.p>0?'win':r.p<0?'loss':''}">${sg(Math.round(r.p*100)/100)}</td></tr>`).join('')+
           '</tbody></table></div>';}).join('');}
/* Nov 16 (Peter): "make a tab, don't show on the bottom - I like the clean look". The board
   stays the default view; the full ledger and the by-month/by-book tables live behind History and
   are only built when that tab is open. */
window.VIEW=window.VIEW||'board';
const viewTabs=()=>{const b=(k,t)=>`<button class="${window.VIEW===k?'on':''}" onclick="VIEW='${k}';render(DATA)">${t}</button>`;
  return `<div class="box vt"><div class="seg two">${b('board','Board')}${b('history','History')}</div></div>`;};
function ledgerHTML(){
  const ALLB=(DATA.all||[]);
  const open=ALLB.filter(b=>!b.result&&b.open), set=ALLB.filter(b=>b.result);
  const byd=o=>{const g={};o.forEach(b=>{const k=ymd(b)||'Earlier';(g[k]=g[k]||[]).push(b);});return g;};
  let h='<h2>Open plays</h2>';
  const og=byd(open), ok=Object.keys(og).sort();
  h+= ok.length?ok.map(k=>{const l=og[k];const risk=l.reduce((a,b)=>a+(b.stake||0),0),win=l.reduce((a,b)=>a+((b.to_pay||0)-(b.stake||0)),0);
      return `<div class="day"><span>${esc(k==='Earlier'?k:dayLabel(k))} · ${l.length} open</span><span>${$(risk)} to win ${$(win)}</span></div>`+
             tableOf(l.map(trOf).join(''));}).join(''):'<p class="sub">No open plays.</p>';
  h+='<h2>Settled</h2>';
  const sg2=byd(set), sk=Object.keys(sg2).sort().reverse();
  h+=sk.map(k=>{const l=sg2[k],r=recordOf(l),p=money(l);
      return `<div class="day"><span>${esc(k==='Earlier'?k:dayLabel(k))} · ${r.w}-${r.l}${r.p?'-'+r.p:''}</span>`+
             `<span class="${p>0?'win':p<0?'loss':''}">${sg(Math.round(p*100)/100)}</span></div>`+tableOf(l.map(trOf).join(''));}).join('');
  /* running totals as their own lines */
  const now=new Date(), dow=(now.getDay()+6)%7, mon=new Date(now);mon.setDate(now.getDate()-dow);
  const monK=mon.toLocaleDateString('en-CA',{timeZone:'America/New_York'});
  const wk=set.filter(b=>(ymd(b)||'')>=monK), wr=recordOf(wk), ar=recordOf(set);
  h+=`<div class="day tot"><span>Week (Mon-Sun) · ${wr.w}-${wr.l}${wr.p?'-'+wr.p:''}</span><span class="${money(wk)>0?'win':money(wk)<0?'loss':''}">${sg(Math.round(money(wk)*100)/100)}</span></div>`;
  h+=`<div class="day tot"><span>Overall · ${ar.w}-${ar.l}${ar.p?'-'+ar.p:''} (${ar.games} games)</span><span class="${money(set)>0?'win':money(set)<0?'loss':''}">${sg(Math.round(money(set)*100)/100)}</span></div>`;
  h+=rankBy(set,tagOf,'By source')+rankBy(set,b=>b.book,'By book')+monthBookHTML();
  return h;}
document.getElementById('app').innerHTML=`<div class="top1"><h1>Bet Tracker</h1><button class="rf" id="rf" onclick="refresh()">↻ Refresh</button></div><p class="sub">Updated ${esc(d.updated)} · settled profit from the books' own numbers</p>
<div class="tiles">${tile('Today',t.today,wl(d.settled.filter(b=>dkey(b)===today)))}${tile('This week',t.week,wl(d.settled))}${tile('This month',t.month,'')}</div>
${viewTabs()}${window.VIEW==='history'?ledgerHTML():dayBox()+calBox()+dayList()+sec('Other open bets',d.unmatched||[],'up')}
<p class="sub">Reads: ${esc(d.reads)}</p>`;
clearTimeout(window._rt);window._rt=setTimeout(refresh,d.live.length?60000:300000);}
async function refresh(){const btn=document.getElementById('rf');if(btn){btn.classList.add('busy');btn.textContent='Refreshing…';}
try{const h=await (await fetch(location.pathname+'?t='+Date.now(),{cache:'no-store'})).text();const m=h.match(/let BLOB=(\\{[^;]*\\});/);
if(m)BLOB=JSON.parse(m[1]);if(PASS)render(await unlock(PASS));}catch(e){if(btn)btn.textContent='↻ Refresh';}}
async function go(pass,save){try{const d=await unlock(pass);PASS=pass;try{if(save)localStorage.setItem('btp',pass)}catch(e){}render(d);}catch(e){const el=document.getElementById('e');if(el)el.textContent='Wrong passphrase.';try{localStorage.removeItem('btp')}catch(_){}}}
document.getElementById('f').onsubmit=e=>{e.preventDefault();go(document.getElementById('p').value,true);};
try{const s=localStorage.getItem('btp');if(s)go(s,false);}catch(e){}
</script></body></html>"""


EXCH_BOOKS = ("ProphetX", "Novig", "Kalshi", "Polymarket US")


def mark_manual_dups(bets):
    """Nov 6 (Peter: "a lot of dupes on the tracker"). A manual note for a bet on an exchange the tracker already reads
    (ProphetX, Novig, Kalshi, Polymarket US) is the SAME bet as that book's row: same book, same stake (to the cent),
    placed within 90 minutes. The note is kept in the state but marked dup_of and left off the page and the tiles; its
    bet name is lent to the book's row (and that row's other fills) when the book gave none.

    Nov 14: book + stake + time narrows the CANDIDATES; it never establishes identity. Every
    candidate must also pass same_event() before dup_of is written. A candidate that matches on
    price and time but fails identity is recorded on the note as dup_rejected with the reason,
    never dropped in silence - a bad link and no link need opposite fixes and must not arrive as
    the same (missing) message."""
    rows = [(k, b) for k, b in bets.items() if not k.startswith("mn|") and b.get("book") in EXCH_BOOKS]
    for k, b in bets.items():
        if not k.startswith("mn|") or b.get("book") not in EXCH_BOOKS:
            continue
        t1 = tparse(b.get("placed")) or tparse(b.get("first_seen"))
        for k2, x in rows:
            if x.get("book") != b["book"] or not x.get("stake") or not b.get("stake") or abs(x["stake"] - b["stake"]) > 0.015:
                continue
            t2 = tparse(x.get("placed")) or tparse(x.get("first_seen"))
            if t1 and t2 and abs((t1 - t2).total_seconds()) > 90 * 60:
                continue
            ok, why = same_event(b, x)
            if not ok:
                b.setdefault("dup_rejected", []).append(f"{k2[:20]}: {why}")
                continue
            b["dup_of"] = k2
            b["dup_why"] = why
            if not x.get("bet"):
                lab = re.sub(r"\s*\(?[-+]\d{3,}\)?\s*$", "", b.get("bet") or "").strip()
                for _, y in rows:
                    if y is x or (x.get("strike") and y.get("strike") == x.get("strike") and not y.get("bet")):
                        y["bet"] = lab
                        y["game"] = y.get("game") or b.get("game")
            break


def group_fills(rows):
    """Nov 6: ProphetX fills one bet in pieces (one trade each). Rows that share a ProphetX strike id show as ONE card:
    stakes, payouts and profit summed, the final score from whichever fill has it. The state keeps every fill."""
    out, grp = [], {}
    for b in rows:
        k = b.get("strike") if b.get("book") == "ProphetX" and b.get("strike") else None
        if not k:
            out.append(b)
            continue
        grp.setdefault(k, []).append(b)
    for k, xs in grp.items():
        if len(xs) == 1:
            out.append(xs[0])
            continue
        xs = sorted(xs, key=lambda z: (z.get("placed") or z.get("first_seen") or ""))
        best = next((x for x in xs if x.get("teams_final")), xs[-1])
        g = {**best}
        g["id"] = f"pxg|{k}"
        g["bet"] = next((x.get("bet") for x in xs if x.get("bet")), "")
        g["game"] = next((x.get("game") for x in xs if x.get("game")), "")
        for f in ("stake", "to_pay"):
            g[f] = round(sum(x.get(f) or 0 for x in xs), 2)
        res = {x.get("result") for x in xs}
        g["result"] = res.pop() if len(res) == 1 else None
        g["profit"] = round(sum(x.get("profit") or 0 for x in xs), 2) if g["result"] else None
        g["open"] = any(x.get("open") for x in xs) and not g["result"]
        g["fills"] = len(xs)
        g["first_seen"] = xs[0].get("first_seen")
        g["settled"] = max((x.get("settled") or "" for x in xs), default="") or None
        out.append(g)
    return out


def self_check(bets, settled_reads, open_ids, now, state):
    """Nov 3 (Peter: "how do we make sure it doesn't happen"): checks every build; a phone alert once per new issue.
    No amounts in the alert (dollars stay in private email). Returns the list of issue lines (counted in the log)."""
    issues = []
    recent = now - timedelta(days=10)

    def when(b):
        return tparse(b.get("game_start")) or tparse(b.get("settled")) or tparse(b.get("first_seen"))

    def label(b):
        t = when(b)
        return f"{b.get('book')} {b.get('bet') or '?'} ({b.get('game') or 'no game'}{', ' + t.astimezone(ET).strftime('%a %b %-d') if t else ''})"

    rows = [b for b in bets.values() if (when(b) or now) >= recent]
    for b in rows:
        if not (b.get("bet") or b.get("game")):
            continue   # ProphetX settlements carry no bet text: nothing to check
        gs, placed = tparse(b.get("game_start")), tparse(b.get("placed")) or tparse(b.get("first_seen"))
        if gs and placed and gs < placed - timedelta(hours=8) and b.get("site") is not True:
            issues.append(("wrong", b, "matched to a game that started before the bet was placed"))
        if b.get("result") and not gs and b.get("site") is False:
            issues.append(("nogame", b, "graded but has no game"))
        tm = b.get("teams") or []
        if len(tm) == 2:
            bt = (toks(b.get("game")) | toks(b.get("bet"))) - WEAK
            pre = {w[:3] for w in bt if len(w) >= 3}
            def hit(t):
                tt = toks(t.get("name")) - WEAK
                return bool(tt & bt) or any(w[:3] in bt or w[:3] in pre for w in tt if len(w) >= 3)
            if not any(hit(t) for t in tm):
                issues.append(("teams", b, "scoreboard teams don't match the bet"))
        if b.get("result") and b.get("site") is False and b.get("id") in open_ids and b.get("book") not in ("Hard Rock", "manual"):
            st = tparse(b.get("settled"))
            if st and now - st > timedelta(hours=24):
                issues.append(("open", b, "graded from a final but the book still lists it open (24 h+)"))
    seen = {}
    for b in rows:
        if not b.get("bet") or b.get("dup_of"):
            continue
        k = (b.get("book"), b.get("bet"), b.get("game_start") or (b.get("settled") or "")[:10], b.get("stake"), b.get("result"),
             b.get("strike") and b.get("id"))   # Nov 6: ProphetX fills of one bet are one card, not duplicates
        if k in seen and (b.get("result") or b.get("open")):
            issues.append(("dup", b, "appears twice"))
        seen[k] = b
    # each book's own settled list this run vs what the tracker holds, by ET settle day (amounts compared, not shown)
    got = {}
    for s in settled_reads:
        t = tparse(s.get("settled"))
        if t and t >= recent:
            k = (s.get("book"), t.astimezone(ET).strftime("%Y-%m-%d"))
            got.setdefault(k, set()).add(s.get("id"))
    for (book, day), ids in got.items():
        held = [i for i in ids if i in bets]
        if len(held) != len(ids):
            issues.append(("count", {"book": book, "bet": f"{day} settled count", "game": f"book {len(ids)}, tracker {len(held)}"},
                           "tracker is missing settled bets the book lists"))
    sent = state.setdefault("check_sent", {})
    new = []
    for kind, b, why in issues:
        fp = hashlib.sha1(f"{kind}|{b.get('id') or ''}|{b.get('book')}|{b.get('bet')}|{b.get('game')}".encode()).hexdigest()[:12]
        if fp not in sent:   # stored once (a timestamp rewrite every run would re-encrypt and commit the state every build)
            new.append(f"- {label(b)}: {why}")
            sent[fp] = iso(now)
    cut = iso(now - timedelta(days=14))
    state["check_sent"] = {k: v for k, v in sent.items() if v >= cut}
    if new:
        try:
            import executor as ex
            # Nov 4 (Peter: bot or actionable alerts only): tracker checks go by email, not to the phone
            ex.send(f"Bets tracker check: {len(new)} new issue(s)", "\n".join(new[:12]) + ("\n..." if len(new) > 12 else "") +
                    "\nClaude will fix; nothing on the books changed.")
        except Exception:
            pass
    LOG["self_check"] = f"ok {len(issues)} issues, {len(new)} new"
    return issues



# Phase 1 (Peter, Nov 14: "Approves"). P1-C identity at first observation, P1-A exact lane provenance.
# REPORT-ONLY and ADDITIVE: neither blocks, drops or rewrites a row, and both touch only rows first seen
# from now on (a legacy row carries no lane_src / ingest_* field and is left exactly as it is).
INGEST_FIELDS = ("league", "game", "game_start", "bet")


def ingest_missing(b):
    """Identity fields a fill row lacks. Line/side is NOT checked here: parse_bet reads any free text as a
    moneyline pick, so it cannot tell a missing line from a real moneyline - clv_ledger's close_for reports that."""
    return [f for f in INGEST_FIELDS if b.get(f) in (None, "", [])]


def stamp_new_row(b, now_iso):
    """First-observation identity record on a NEW row; never overwritten afterwards."""
    if "ingest_missing_first" not in b:
        b["ingest_missing_first"] = ingest_missing(b)
        b["ingest_checked"] = now_iso


def assign_lane_src(b, index, lane_of):
    """Exact registry lane when the row's order_ref resolves; otherwise keep any existing (fuzzy) lane but say so.
    Returns the lane_src written. A deterministic lane that disagrees with the fuzzy one is kept beside it."""
    hit = lane_of(b.get("order_ref"), index, b.get("book")) if b.get("order_ref") else None
    if hit:
        if b.get("lane") and b["lane"] != hit[0]:
            b["lane_fuzzy"] = b["lane"]
        b["lane"], b["strategy_key"], b["lane_src"] = hit[0], hit[1], "registry-order-id"
    elif b.get("source") not in (None, "", "bot") and not b.get("lane"):
        b["lane_src"] = "manual-source"
    elif b.get("lane"):
        b["lane_src"] = "fuzzy-join"
    else:
        b["lane_src"] = "none"
    return b["lane_src"]


CLAUDE_HOLDS = "holds/claude_open.json"


def open_hold_rows(bets):
    """Peter's open bets, games and sides only - no stakes, prices or payouts - in holds/tracker_pending.json's shape."""
    rows = []
    for b in bets:
        # Peter's own bets only: the bot's exposure is already held by the shared unit ledger, and listing its own
        # fills here would make its next pass (a BM1 re-post, a resting remainder) read its own bet as Peter's.
        if str(b.get("source") or "").strip().lower() == "bot":
            continue
        bet = str(b.get("bet") or "").strip()
        game = str(b.get("game") or "").strip() or " @ ".join(b.get("teams") or [])
        if not bet or not game:
            continue
        st = tparse(b.get("game_start"))
        rows.append({"bet": bet, "game": game, "event_et": st.astimezone(ET).strftime("%Y-%m-%d") if st else "",
                     "book": b.get("book") or "", "source": b.get("source") or ""})
    return sorted(rows, key=lambda r: (r["event_et"], r["game"], r["bet"], r["book"]))


def publish_open_holds(bets, now):
    """Dec 12 (Peter, 11:24-11:25 PM: "Muse tracker needs to be updated always" / "You have to update it"). Muse's
    export is nightly and did not arrive tonight, so the bot's guard against betting the other side of an open bet was
    a day old. This tracker rebuilds every few minutes from Novig, Kalshi, ProphetX, Polymarket US and the manual notes,
    so its open bets are written to the private store for positions.tracker_positions to read ALONGSIDE Muse's export -
    a union, so it can only add holds. Written only when the rows change (the store is near its quota). Counts only."""
    try:
        import registry as _rg
        if not _rg.enabled():
            return "skipped (no registry token)"
        rows = open_hold_rows(bets)
        old, _w = _rg.read_json(CLAUDE_HOLDS)
        if isinstance(old, dict) and old.get("rows") == rows:
            return f"ok {len(rows)} open (unchanged)"
        _rg.put_json(CLAUDE_HOLDS, {"written_utc": iso(now), "source": "Claude Bet Tracker open bets "
                                    "(games and sides only)", "rows": rows}, message="holds: claude tracker open bets")
        return f"ok {len(rows)} open (written)"
    except Exception as e:
        return f"failed ({type(e).__name__})"


EXPIRE_AFTER_H = 6


def expire_open(bets, open_ids, now):
    """Dec 13 (Peter: "Make sure all expired games are not pending if they past"). An open row whose game started more
    than EXPIRE_AFTER_H hours ago is not pending: the game is over. It is taken out of the open lists (the pending and
    live counts, at-risk, and the holds the bot reads) and labelled UNGRADED - never silently dropped, and never given
    a result it has not earned. A venue that still lists the bet open is left alone (the book is the authority); a
    manual note has no such authority, so it is always judged here. A later grade clears the flag by setting a result.

    MEASURED Dec 13: 20 open rows on games 4-8 days old, all Hard Rock notes. Their game_start had drifted forward - the
    grading pass re-pinned an ungraded row to the NEXT game of either team each build once its own game left the ESPN
    window - so they stayed 'open' against games they were never on. Returns the number newly expired."""
    n = 0
    for k, b in bets.items():
        if b.get("result") or b.get("dup_of") or not b.get("open"):
            continue
        if not k.startswith("mn|") and k in open_ids:
            continue
        gs = tparse(b.get("game_start"))
        if gs and gs < now - timedelta(hours=EXPIRE_AFTER_H):
            b["open"] = False
            b["expired"] = True
            n += 1
    return n


def main():
    if not PASS:
        print("Tracker: TRACKER_PASSPHRASE not set; skipped")
        return
    now = datetime.now(timezone.utc)
    d = now.astimezone(ET)
    day0 = d.replace(hour=0, minute=0, second=0, microsecond=0)
    week0 = day0 - timedelta(days=day0.weekday())
    month0 = day0.replace(day=1)
    since = min(week0, month0)
    try:
        state = dec(json.load(open(STATE)))
    except Exception:
        state = {"bets": {}}
    before = json.dumps(state, sort_keys=True)
    bets = state["bets"]
    prev_ids = set(bets)   # P1-A/C: rows already held before this run are legacy for the Phase 1 stamps

    import time as _t
    T = {}   # seconds per read (log only), to find what slows the tracker
    # Nov 12 (Peter, "fix board"). These timings were collected here and printed only at the END of
    # main(), which is useless for the failure that is actually happening: the bets-board job has
    # timeout-minutes: 9 and this step was CANCELLED at 9m15s on three separate runs, skipping
    # "Build the board" entirely, so the board has not published since 2026-11-11T22:42Z. A
    # cancelled step prints nothing, so every one of those runs told us nothing about where the
    # nine minutes went. Each phase now reports as it finishes, flushed, with a running total - so
    # even a killed run leaves the evidence behind. Log only: counts and clock readings, no
    # amounts, and it changes no read, no decision and no result.
    _t_start = _t.time()

    def _phase(label, secs):
        T[label] = round(secs)
        print(f"tracker phase: {label:<22} {secs:6.1f}s   (total {_t.time() - _t_start:6.1f}s "
              f"of a 9m00s step budget)", flush=True)

    opened, settled = [], []
    for name, fn in (("prophetx", read_prophetx), ("kalshi", lambda: read_kalshi(since)), ("polymarket_us", lambda: read_pmus(since)),
                     ("novig", read_novig)):
        t0 = _t.time()
        try:
            o, s = fn()
            opened += o
            settled += s
        except (Exception, SystemExit) as e:
            LOG[name] = f"failed ({type(e).__name__})"
        _phase(name, _t.time() - t0)
    t0 = _t.time()
    IMAP_CACHE.update(state.get("imap_cache") or {})
    try:
        man, keys = read_manual_and_bot()
    except (Exception, SystemExit) as e:
        man, keys = [], set()
        LOG["manual"] = f"failed ({type(e).__name__})"
    _phase("manual+bot (gmail)", _t.time() - t0)
    T.update(IMAP_T)
    for _k, _v in sorted(IMAP_T.items(), key=lambda kv: -float(kv[1] or 0)):
        print(f"tracker imap:  {_k:<22} {float(_v or 0):6.1f}s", flush=True)
    IMAP_CACHE["b"] = dict(list(IMAP_CACHE["b"].items())[-400:])
    IMAP_CACHE["m"] = dict(list(IMAP_CACHE["m"].items())[-200:])
    state["imap_cache"] = IMAP_CACHE
    t0 = _t.time()
    games = espn_games([d - timedelta(days=1), d, d + timedelta(days=1)])
    # Nov 3 (Peter: Street Value bets placed today "should be under Saturday's and Sunday's date"): football bets are
    # often placed days ahead, so NFL / college football schedules are read 6 days out (one game a week per team).
    games += espn_games([d + timedelta(days=k) for k in range(2, 7)], leagues=("NFL", "NCAAF"))
    T["espn"] = round(_t.time() - t0)

    # Nov 5 (Peter: the tracker showed a $200 loss on a $10 bet, and two rows for one play).
    # Collapse re-sent notes, then move any row still under the old line-hash id onto the stable
    # one so the "stake added later" branch below can correct it instead of a duplicate appearing.
    man = man_collapse(man_resends(bets, man))
    _again = [dict(b) for b in man if resent(b)]
    for b in man:
        b.pop("_sent", None), b.pop("_src", None)
    _retired = man_migrate(bets, man)
    LOG["man_rows"] = f"{len(man)} after collapse" + (f", retired {len(_retired)}" if _retired else "")
    open_ids = set()
    for b in opened + man:
        open_ids.add(b["id"])
        prev = bets.get(b["id"]) or {}
        if prev.get("result") and not prev.get("site") and pin_bad({**prev, "placed": b.get("placed") or prev.get("placed")}):   # Nov 3: graded on the wrong (earlier) game
            prev = {k: v for k, v in prev.items() if k not in ("result", "profit", "settled", "game_start", "teams", "teams_final",
                                                              "g_state", "g_detail", "status", "score")}
        if prev.get("result"):
            if b["id"].startswith("mn|") and b.get("stake") and prev.get("stake") != b["stake"]:   # stake added later
                r = prev["result"]
                prev.update(stake=b["stake"], to_pay=b.get("to_pay"), source=b.get("source"), price=prev.get("price") or b.get("price"),
                            profit=round((b["to_pay"] - b["stake"]) if r == "W" and b.get("to_pay") else (-b["stake"] if r == "L" else 0.0), 2))
            elif b["id"].startswith("mn|") and b.get("to_pay") and not prev.get("to_pay") and prev.get("stake") == b.get("stake"):
                # Nov 10: the note's price was unparsed (bare "-120"), so the row was graded without a payout. Same stake,
                # same VERIFIED result (never touched here): only the price, payout and the profit that follows from them.
                r = prev["result"]
                prev.update(price=b.get("price"), to_pay=b["to_pay"],
                            profit=round((b["to_pay"] - b["stake"]) if r == "W" else (-b["stake"] if r == "L" else 0.0), 2))
            continue
        if novig_main(b):
            # Dec 18: Peter's own Novig wallet. The bot trades only from its auto-place sub-wallet, every bot order
            # carrying a clientId (all 160 sub-wallet fills; none of the 194 main-wallet fills). A game+side key match
            # had tagged 4 of Peter's BM1 manual plays (bot order unfilled -> he bet it by hand) as bot fills. Only the
            # ledger's order-id join (ledger_attribution, below) can make a main-wallet fill a bot fill.
            b["source"] = b.get("source") or (prev.get("source") if prev.get("source") not in (None, "bot") else "Peter")
        else:
            b["source"] = b.get("source") or ("bot" if bot_match(b, keys) or prev.get("source") == "bot" else "Peter")
        b["first_seen"] = prev.get("first_seen") or iso(now)
        bets[b["id"]] = {**prev, **{k: v for k, v in b.items() if v not in (None, "")}, "open": True}
    # Kalshi settlements carry only a ticker: join them to the open row we saw before (game + bet text)
    for s in settled:
        if s["book"] == "Kalshi":
            prev = next((v for v in bets.values() if v.get("ticker") == s.get("ticker") and v.get("game")), None)
            if prev:
                s = {**prev, **{k: v for k, v in s.items() if k not in ("game", "bet")}}
                bets.pop(prev["id"], None)
        elif s["book"] == "ProphetX":
            pass
        elif s["book"] == "Polymarket US":   # Nov 6: the open row (pm|<slug>|<outcome>) stayed beside its settlement
            m_ = re.search(r"\[([^\]]+)\]", s["id"])
            if m_:
                old_ = bets.pop(f"pm|{m_.group(1)}|{s.get('bet')}", None)
                if old_:
                    s = {**{k: v for k, v in old_.items() if k not in ("id", "open")}, **s}
        s["open"] = False
        prev_src = (bets.get(s["id"]) or {}).get("source")
        if novig_main(s):      # Dec 18: see the open-row note above - a key match never makes Peter's wallet a bot fill
            s["source"] = s.get("source") or (prev_src if prev_src not in (None, "bot", "Peter") else None) or "Peter"
        else:
            s["source"] = s.get("source") or ("bot" if bot_match(s, keys) or prev_src == "bot" else None) or \
                (prev_src if prev_src and prev_src != "Peter" else None) or "Peter"
        bets[s["id"]] = {**(bets.get(s["id"]) or {}), **{k: v for k, v in s.items() if v not in (None, "")}}   # Nov 2: a settlement row
        # without price / payout (Novig losses) no longer wipes the price the open row already had
    # settled bets from earlier days this week need their own ESPN dates (scores shown on every card)
    have = {g["start"][:10] for g in games if g.get("start")}
    extra = set()
    for b in bets.values():
        if b.get("teams_final"):
            continue
        t0 = tparse(b.get("game_start")) or tparse(b.get("settled"))
        if t0 and t0 >= week0 - timedelta(days=1):
            for dd in (t0.astimezone(ET), t0.astimezone(ET) - timedelta(days=1)):
                if dd.date() < (d - timedelta(days=1)).date():
                    extra.add(dd.replace(hour=12))
    for b in bets.values():   # Nov 3: an ungraded bet placed before yesterday needs the schedule from its placed day on
        if b.get("result") and not (b.get("site") is False and not b.get("game_start")):
            continue
        t0 = tparse(b.get("placed")) or tparse(b.get("first_seen"))
        if t0 and t0 >= week0 - timedelta(days=7):
            for k in range(0, 4):
                dd = (t0.astimezone(ET) + timedelta(days=k)).replace(hour=12)
                if dd.date() < (d - timedelta(days=1)).date():
                    extra.add(dd)
    if extra:
        games += espn_games(sorted(extra)[:14])
    # Nov 18 (Peter): tie each settled Kalshi / Polymarket US row to the start time its own open row
    # carried. Runs BEFORE the scoreboard pin below so a row that can be re-tied from the venue's own
    # record is never left to depend on the game still being inside the ESPN window - that timing luck
    # is what left 353 rows permanently unscored. Counts only; nothing is invented.
    _inh_ok, _inh_no = inherit_game_start(bets)
    LOG["game_start_inherit"] = f"adopted {_inh_ok}, still missing {_inh_no}"
    for b in bets.values():
        # undo an earlier bad pin: a game more than 2 days from when the bet settled is not its game
        gs, ss = tparse(b.get("game_start")), tparse(b.get("settled"))
        if gs and ss and abs((gs - ss).total_seconds()) > 48 * 3600 and b.get("book") != "Novig" and b.get("site") is not False:
            for f in ("game_start", "teams", "teams_final", "g_state", "g_detail"):   # (Nov 3: never a bet we graded from
                b.pop(f, None)                                                       # its own ESPN final)
        if not b.get("game_start") and b.get("teams"):   # Nov 3: a scoreboard left over from a dropped pin is another game's
            for f in ("teams", "teams_final", "g_state", "g_detail"):
                b.pop(f, None)
        if not b.get("result") or b.get("teams_final"):
            continue
        near = tparse(b.get("game_start")) or (None if b.get("site") is False and (b.get("placed") or b.get("first_seen"))
                                                 else tparse(b.get("settled")))
        g = match_game(b, games, near) if near or b.get("site") is False else None   # Nov 3: graded by us -> its placed-date game
        if g:
            attach(b, g)
    try:
        _g, _m = heal_pins(bets, _again)
        games += _g
        LOG["resent_notes"] = f"ok {len(_again)} re-sent, {_m} put back on their own game"
    except Exception as e:
        LOG["resent_notes"] = f"failed ({type(e).__name__})"
    print(f"re-sent notes: {LOG['resent_notes']}", flush=True)
    # bets that left the open list without a site settlement (Novig, manual): grade from the final score
    nm = [0, 0]
    for k, b in list(bets.items()):
        if b.get("result"):
            continue
        g = match_game(b, games)
        # Dec 13: a row whose own game is long over is never re-pinned to a LATER game of the same teams - that drift is
        # what kept finished bets 'open' for days. It stays on its game and is expired below if it cannot be graded.
        _own, _new = tparse(b.get("game_start")), tparse(g.get("start")) if g else None
        if g and _own and _new and _own < now - timedelta(hours=EXPIRE_AFTER_H) and _new > _own + timedelta(hours=EXPIRE_AFTER_H):
            g = None
        nm[0 if g else 1] += 1
        if g:
            b["game_start"] = g["start"]
            st, outc = read_status(b, g) if g["state"] in ("in", "post") else ("", None)
            b["status"], b["score"] = st, score_line(g)
            attach(b, g)
            if outc and (k not in open_ids or b["book"] in ("Novig", "Hard Rock", "manual")) and b["book"] not in ("ProphetX", "Kalshi", "Polymarket US"):
                b["result"] = outc
                b["profit"] = round((b["to_pay"] - b["stake"]) if outc == "W" and b.get("to_pay") and b.get("stake") else
                                    (-(b.get("stake") or 0) if outc == "L" else 0.0), 2)
                gst = tparse(g.get("start"))   # Nov 3: settle time = about the game's end, not this run
                b["settled"], b["site"], b["open"] = iso(min(now, gst + timedelta(hours=4)) if gst else now), False, False
        elif k not in open_ids and b["book"] in ("ProphetX", "Kalshi", "Polymarket US") and not b.get("result"):
            b["open"] = False   # left the book's open list; its site settlement will arrive in a later read

    mark_manual_dups(bets)
    for b in bets.values():
        if b.get("source") == "Peter" and reclass(b):
            b["source"] = "ntfy (Peter manual)"

    # Nov 11 (Peter: "feed of the bet - lane, Street Value, etc."): label each bet's lane. Display only.
    try:
        import clv_ledger as _cl
        _sv = _cl.sv_registry(days=10)
    except Exception:
        _sv = []
    for b in bets.values():
        try:
            if b.get("source") == "bot":
                if not b.get("lane"):
                    b["lane"] = bot_row_lane(b)
            elif _sv and b.get("source") != "Street Value":
                gs = tparse(b.get("game_start"))
                pb = parse_bet(b.get("bet"), b.get("flip"))
                bt = toks(b.get("game")) | toks(b.get("bet"))
                for p in _sv:
                    d = tparse(p["date"] + "T12:00:00Z") if p.get("date") else None
                    pp = parse_bet(p.get("bet"))
                    if (d and gs and abs((gs - d).total_seconds()) > 4 * 86400) or not pb or not pp or pb[0] != pp[0]:
                        continue
                    if toks(p.get("game")) & bt and (pb[0] == "total" and pb[1] == pp[1] or toks(str(pb[1])) & toks(str(pp[1]))):
                        b["source"] = "Street Value"
                        break
        except Exception:
            pass

    # P1-A / P1-C: NEW rows only (not held before this run), plus rows that already carry a Phase 1 lane_src
    # and are still unresolved (the registry can lag the first sighting). Legacy rows are not touched.
    try:
        _idx = {}
        try:
            import registry as _rg
            if _rg.enabled():
                _idx = _rg.order_lane_index(_rg.rows() or [])
        except Exception:
            _idx = {}
        _n = collections.Counter()
        _nowi = iso(now)
        for _k, b in bets.items():
            if _k not in prev_ids:
                stamp_new_row(b, _nowi)
                _n["new"] += 1
                _n["new_missing"] += 1 if b["ingest_missing_first"] else 0
            if _k not in prev_ids or b.get("lane_src") in ("none", "fuzzy-join", "manual-source"):
                _n[assign_lane_src(b, _idx, _rg.lane_of if _idx else (lambda *_a: None))] += 1
        LOG["phase1"] = (f"ok new {_n['new']} missing-identity {_n['new_missing']} lane exact {_n['registry-order-id']} "
                         f"fuzzy {_n['fuzzy-join']} manual {_n['manual-source']} none {_n['none']}")
    except Exception as _e:
        LOG["phase1"] = f"failed ({type(_e).__name__})"

    def et_date(s):
        t = tparse(s)
        return t.astimezone(ET) if t else None

    def gdate(b):
        return et_date(b.get("game_start")) or et_date(b.get("settled"))

    # ---------------------------------------------------------------- authoritative source attribution
    # Nov 27 (Peter): "Correct the underlying attribution, not just one report. They must not appear in
    # both manual and bot performance."
    #
    # MEASURED: 24 ProphetX bot fills were tagged "Peter" and counted in his MANUAL record while the
    # ledger proved them bot by order id, so executed_clv's fix put them in the BOT record too - the same
    # 24 fills in both. The cause is above, at the settled-row source line: a row is tagged bot only when
    # bot_match() hits the key set from bot_keys(None, days=2) - a TWO-DAY key window - and once a row is
    # stored as "Peter" that tag is sticky, because the fallback chain treats a stored "Peter" as no
    # evidence and lands on "Peter" again. A fill whose key missed its window is therefore manual forever.
    #
    # The ledger's order-id join is the authority (Peter, 16 Nov: "live lane attribution must come from the
    # reporting ledger/order IDs"), so it outranks the key-window tag. This runs AFTER the settled loop so
    # this build's own fills are attributed now rather than one build late, and it writes through to
    # state["bets"] below - the store every report and the nightly CSV read, not one report's view.
    #
    # FAIL CLOSED: no ledger, no passphrase, or any error re-attributes NOTHING and says so. An unreadable
    # authority must never move a row between the manual and bot records in either direction, and a row the
    # ledger does not place stays exactly as it was (Peter, 16 Nov: unresolved ownership stays separate).
    LOG["ledger_attr"] = ledger_attribution(bets)

    LOG["expired"] = f"ok {expire_open(bets, open_ids, now)} newly UNGRADED (finished games), " \
                     f"{sum(1 for b in bets.values() if b.get('expired') and not b.get('result'))} held in all"
    sett = [b for b in bets.values() if b.get("result") in ("W", "L", "P") and not b.get("dup_of")]
    tile = lambda t0: round(sum(b.get("profit") or 0 for b in sett if gdate(b) and gdate(b) >= t0), 2)
    live, up, unm = [], [], []
    for b in group_fills([b for b in bets.values() if not b.get("dup_of")]):
        if b.get("result") or not b.get("open"):
            continue
        st = et_date(b.get("game_start"))
        b["when"] = st.strftime("%a %-I:%M %p") if st else ""
        if not b.get("game_start"):
            unm.append(b)
        elif st and st <= d:
            live.append(b)
        else:
            up.append(b)
    up.sort(key=lambda b: b.get("game_start") or "")
    LOG["holds"] = publish_open_holds(live + up + unm, now)
    week_settled = sorted(group_fills([b for b in sett if gdate(b) and gdate(b) >= week0]), key=lambda b: b.get("settled") or "", reverse=True)
    # keep 45 days of history in the state
    cut = iso(now - timedelta(days=45))
    state["bets"] = {k: v for k, v in bets.items() if not v.get("result") or (v.get("settled") or "") >= cut}
    try:
        self_check(bets, settled, open_ids, now, state)
    except Exception as e:
        LOG["self_check"] = f"failed ({type(e).__name__})"
    view = {"updated": d.strftime("%a %b %-d, %-I:%M %p ET"),
            "tiles": {"today": tile(day0), "week": tile(week0), "month": tile(month0)},
            "live": live, "upcoming": up, "settled": week_settled, "unmatched": unm,
            "all": [{k: b.get(k) for k in ("bet", "price", "stake", "to_pay", "book", "source", "result", "profit", "teams",
                                           "game", "league", "g_state", "g_detail", "status", "game_start", "settled",
                                           "first_seen", "open", "site", "when", "lane", "expired")}
                    for b in group_fills([x for x in state["bets"].values() if not x.get("dup_of")])
                    if b.get("result") or b.get("open") or b.get("expired")],
            "graded_note": "Novig and manual bets graded from final scores" if any(b.get("site") is False for b in sett) else "",
            "reads": ", ".join(f"{k} {'ok' if str(v).startswith('ok') else 'failed'}" for k, v in LOG.items())}
    if json.dumps(state, sort_keys=True) != before:   # re-encrypt (new IV) only when the bets changed: fewer commits
        os.makedirs("tracker", exist_ok=True)
        with open(STATE, "w") as f:
            json.dump(enc(state), f)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "index.html"), "w") as f:
        f.write(PAGE.replace("__BLOB__", json.dumps(enc(view))))
    print("Tracker:", "; ".join(f"{k} {v}" for k, v in LOG.items()), f"| games matched {nm[0]}, not matched {nm[1]}",
          f"| open {len(live) + len(up) + len(unm)}, settled this week {len(week_settled)}",
          "| seconds: " + ", ".join(f"{k} {v}" for k, v in T.items()))   # counts only


if __name__ == "__main__":
    main()
