#!/usr/bin/env python3
"""
Open positions on every book the executor can bet, for duplicate / conflict checks (Oct 25, 2026).

READ-ONLY: every call here is a GET (ProphetX: its login POST, then GETs). No orders, no transfers.
Each book returns a list of held sides, or None when it couldn't be read (the executor treats None as "unknown").
Public-log rule: nothing in here prints amounts; the report only says which books were checked.

A held side is normalized to: {book, game (title text), date (YYYY-MM-DD or None), mtype, label, flip}
  mtype: moneyline / spread / total;  label: text naming the team or Over/Under of the side bought
  flip: True when the position is the NO / short side of `label` (so the held side is the OTHER team / total side)
"""
import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import liquidity_monitor as lm

STATS = {}        # book -> counts / field names for the manual check (no amounts)
WHY = {}          # book -> reason it was unavailable (shown in the private email, never in the Actions log)
MONTHS = {m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}


def _date(text):
    s = text or ""
    m = re.search(r"(20\d\d)-(\d\d)-(\d\d)", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(\d\d)(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d\d)", s.upper())
    if m:
        return f"20{m.group(1)}-{MONTHS[m.group(2)]:02d}-{int(m.group(3)):02d}"
    return None


def _mtype_from_text(label, title=""):
    t = f"{label} {title}".lower()
    if re.search(r"\b(over|under)\b", t) and ("total" in t or re.search(r"\b(over|under)\s*\d", t)):
        return "total"
    if re.search(r"[+-]\d+(\.\d+)?", label or "") or "spread" in t or "wins by" in t:
        return "spread"
    return "moneyline"


# ---------------------------------------------------------------- Kalshi (signed GET)
K_API = os.environ.get("KALSHI_API", "") or "https://api.elections.kalshi.com/trade-api/v2"


def _kalshi_get(path, params=None):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519, padding
    key = serialization.load_pem_private_key(os.environ["KALSHI_PRIVATE_KEY"].strip().encode(), password=None)
    ts = str(int(time.time() * 1000))
    msg = (ts + "GET" + urllib.parse.urlparse(K_API).path.rstrip("/") + path).encode()
    sig = key.sign(msg) if isinstance(key, ed25519.Ed25519PrivateKey) else key.sign(
        msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    req = urllib.request.Request(K_API + path + ("?" + urllib.parse.urlencode(params) if params else ""), headers={
        "KALSHI-ACCESS-KEY": os.environ["KALSHI_KEY_ID"].strip(), "KALSHI-ACCESS-TIMESTAMP": ts,
        "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(), "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


_KEV = {}   # Kalshi event ticker -> event title (team names)


def kalshi_positions():
    if not os.environ.get("KALSHI_KEY_ID") or not os.environ.get("KALSHI_PRIVATE_KEY"):
        WHY["kalshi"] = "no key"
        return None
    try:
        out, cursor = [], None
        for _ in range(5):
            d = _kalshi_get("/portfolio/positions", {"limit": 200, "count_filter": "position", **({"cursor": cursor} if cursor else {})})
            for p in d.get("market_positions") or []:
                q = lm.num(p.get("position_fp")) if p.get("position_fp") is not None else lm.num(p.get("position"))
                if not q:
                    continue
                tk = p.get("ticker") or p.get("market_ticker") or ""
                et = tk.split("-")[0].upper()
                mtype = "moneyline" if et.endswith("GAME") else "spread" if "SPREAD" in et else "total" if "TOTAL" in et else None
                if not mtype:
                    continue
                mk = (lm.get(f"{K_API}/markets/{tk}") or {}).get("market") or {}
                # Oct 29 (NO-read proof): a market's own title has no team names ("Full Game: Over 251.5 points scored",
                # "Phoenix wins"), so the game never matched an alert. Use the EVENT title ("Sacramento at New Orleans").
                et_full = mk.get("event_ticker") or tk.rsplit("-", 1)[0]
                if et_full not in _KEV:
                    try:
                        _KEV[et_full] = ((lm.get(f"{K_API}/events/{et_full}") or {}).get("event") or {}).get("title") or ""
                    except Exception:
                        _KEV[et_full] = ""
                out.append({"book": "kalshi", "game": _KEV[et_full] or mk.get("title") or "", "date": _date(tk), "mtype": mtype,
                            "label": mk.get("yes_sub_title") or mk.get("subtitle") or mk.get("title") or "", "flip": q < 0})
            cursor = d.get("cursor")
            if not cursor:
                break
        return out
    except Exception as ex:
        WHY["kalshi"] = str(ex)[:100]
        return None


# ---------------------------------------------------------------- Polymarket US (signed GET)
PM_API = "https://api.polymarket.us"


def pmus_positions():
    if not os.environ.get("PMUS_KEY_ID") or not os.environ.get("PMUS_SECRET_KEY"):
        WHY["polymarket_us"] = "no key"
        return None
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519
        key = ed25519.Ed25519PrivateKey.from_private_bytes(base64.b64decode(os.environ["PMUS_SECRET_KEY"].strip())[:32])
        path = "/v1/portfolio/positions"
        ts = str(int(time.time() * 1000))
        req = urllib.request.Request(PM_API + path, headers={
            "X-PM-Access-Key": os.environ["PMUS_KEY_ID"].strip(), "X-PM-Timestamp": ts,
            "X-PM-Signature": base64.b64encode(key.sign(f"{ts}GET{path}".encode())).decode(), "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode())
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
        out = []
        for p, slug in items:
            md = p["marketMetadata"]
            q = None
            for k in ("netPosition", "netPositionDecimal", "position", "qtyDecimal", "qty", "quantity"):
                v = p.get(k)
                v = v.get("value") if isinstance(v, dict) else v
                if lm.num(v) is not None:
                    q = lm.num(v)
                    break
            if not q:
                continue
            label = md.get("outcome") or ""
            title = md.get("title") or ""
            out.append({"book": "polymarket_us", "game": title, "date": _date(md.get("eventSlug") or md.get("slug") or slug),
                        "mtype": _mtype_from_text(label, title), "label": label, "flip": q < 0})
        return out
    except Exception as ex:
        WHY["polymarket_us"] = str(ex)[:100]
        return None


# ---------------------------------------------------------------- ProphetX (login + GET)
def px_positions():
    """ProphetX trades carry only strike_id (no event/selection name), so each open trade's strike_id is looked up in
    the selections of current games' markets (games from 12 h ago to 8 days ahead)."""
    import book_check as bc
    if not bc.PX_ACCESS or not bc.PX_SECRET:
        WHY["prophetx"] = "no key"
        return None
    try:
        _t = {}
        _tl = time.time()
        if not bc.px_login():
            WHY["prophetx"] = "login failed"
            return None
        _t["px_login"] = time.time() - _tl
        # Oct 30: open bets live on the TRADING account (the balance read showed 3 open ProphetX bets this key couldn't
        # see), so read trades with the trading key when it is set; the data key still does the game/market walk.
        trades = None
        _tt = time.time()
        try:
            import px_live
            if px_live.ACCESS and px_live.SECRET and px_live.login():
                trades = px_live.trades()
        except Exception:
            trades = None
        if trades is None:
            trades = ((bc.px_call("/v4/mm/get_trades").get("data") or {}).get("trades")) or []
        _t["get_trades"] = time.time() - _tt
        # ONE-LINE DIAGNOSTIC, names only, no values (Nov 10). Settles whether attribution can move
        # off the Gmail order registry: that is only possible if the venue returns external_id on a
        # TRADE. Nothing in px_live ever reads external_id back off a trade, so it was unverified,
        # and removing the Gmail registry on the assumption would have broken the daily stop rather
        # than improved it. This piggybacks on a read this job already makes - no extra call.
        try:
            import px_live as _pl
            _f = _pl.trade_fields(trades)
            print(f"trade fields ({len(trades)} trade(s)): {_f}")
            print(f"  external_id present on a trade: {'external_id' in _f}"
                  f"   <- if True, the Gmail order registry can be retired")
        except Exception as _e:
            print(f"trade-field probe skipped ({type(_e).__name__})")
        DONE = ("profit", "loss", "win", "won", "lose", "lost", "push", "void", "refund", "cancel")
        open_ = [t for t in trades if not any(w in str(t.get("winning_status") or "").lower() for w in DONE)
                 and not any(w in str(t.get("status") or "").lower() for w in ("settled", "cancel", "void"))]
        want = {str(t.get("strike_id")) for t in open_ if t.get("strike_id")}
        found, now = {}, datetime.now().astimezone()
        # Nov 11: the strike->game walk is wrapped SEPARATELY from the trades fetch above.
        #
        # Measured on run 43079165131: ProphetX answered at 3.94s per call (vs 0.14s in the other
        # pass of the same job) and ONE of 45 calls came back unusable. That single failure
        # propagated to the outer handler, returned None, and made the venue "blind" - which
        # blocked every live order for the run, on all four venues.
        #
        # That is the wrong blast radius. get_trades SUCCEEDED: all 100 open trades are known, so
        # exposure IS known. The walk only resolves each trade's strike_id to a game and market for
        # the conflict check, and an unresolved strike is ALREADY tolerated and reported as
        # prophetx_partial ("usually games already underway"). A failure here therefore degrades
        # to the existing partial case, not to blindness.
        #
        # A failure to read the TRADES still returns None and still blinds the venue, because that
        # is the case where exposure genuinely cannot be verified. Exposure is never assumed zero.
        # Nov 11 (Peter): PERSISTENT STRIKE IDENTITY CACHE. Resolving every open strike on every
        # run meant walking the whole ProphetX catalogue each time - 45 calls / 177.4s when the
        # venue was answering at 3.94s each. A strike_id names one selection in one market and
        # never changes meaning, so it is resolved ONCE and remembered.
        #
        # ENTITY DATA ONLY. The cache answers "what IS this strike". It never answers what is held
        # or what it is worth: the trades list above is always read live, and prices are never
        # taken from here. A malformed entry is ignored, so a corrupt cache degrades to the walk.
        t0 = time.time()
        cached = {}
        _tc = time.time()
        try:
            import registry as _rg
            cached = _rg.strike_map()
        except Exception as ex:
            WHY["prophetx_cache"] = f"strike cache unavailable: {str(ex)[:60]}"
        _t["strike_map"] = time.time() - _tc
        hits = 0
        _need = ("game", "date", "mtype", "label")
        for sid in list(want):
            rec = cached.get(sid)
            # validated HERE as well as in strike_map(): a wrong identity is worse than a miss, and
            # a miss only costs a lookup. Anything incomplete falls through to the walk.
            if isinstance(rec, dict) and all(rec.get(f) for f in _need):
                found[sid] = dict(rec, book="prophetx", strike_id=sid, flip=False)
                hits += 1
        # only the MISSES are walked, and the walk still breaks as soon as nothing is outstanding
        _tw = time.time()
        complete, skipped = (True, 0) if not (want - set(found)) else _walk(bc, want, found, now)
        _t["_walk"] = time.time() - _tw
        try:
            fresh = {sid: r for sid, r in found.items() if sid not in cached}
            _tp = time.time()
            if fresh:
                import registry as _rg2
                _rg2.put_strikes(fresh)
            _t["put_strikes"] = time.time() - _tp
        except Exception as ex:
            WHY["prophetx_cache_write"] = str(ex)[:60]
        WHY["prophetx_timing"] = ", ".join(f"{k}={v:.1f}s" for k, v in sorted(_t.items(), key=lambda kv: -kv[1]))
        WHY["prophetx_walk_s"] = (f"{time.time() - t0:.1f}s, {len(found)}/{len(want)} strikes resolved "
                                  f"({hits} from cache, {skipped} read(s) failed)")
        STATS["prophetx"] = {"trades": len(trades), "open_fills": len(open_), "open_strikes": len(want),
                             "matched_strikes": len(found), "walk_complete": complete}
        unresolved = want - set(found)
        if unresolved and not complete:
            # Nov 11, CORRECTING d40453e. That commit let ANY walk failure degrade to "partial",
            # and partial means the unresolved positions are invisible to the conflict check - so
            # the bot could take the opposite side of a position it holds. Fail-OPEN on
            # first-side-stays, introduced by me while fixing the blast radius of a single bad call.
            #
            # The existing tolerance for unresolved strikes rests on a specific rationale: a strike
            # absent from every CURRENT market belongs to a game already underway, and a started
            # game cannot conflict with a pregame bet. That holds only when the walk COMPLETED and
            # genuinely did not find it. When calls failed, the strike may sit in a market we never
            # managed to read, and the rationale does not apply.
            #
            # So: unresolved AND incomplete -> blind. Exposure cannot be verified, nothing is
            # placed on any venue, and Peter is told which venue and why.
            WHY["prophetx"] = (f"strike lookup incomplete ({skipped} read(s) failed) with "
                               f"{len(unresolved)} of {len(want)} open bets unidentified - "
                               f"conflict status cannot be established")
            return None
        if unresolved:   # walk COMPLETED: usually games already underway (their markets close) - those can't conflict with a pregame bet
            WHY["prophetx_partial"] = f"{len(unresolved)} of {len(want)} open bets not matched to a game (likely started)"
        if skipped:      # every strike resolved anyway, so the failures cost nothing
            WHY["prophetx_walk"] = f"{skipped} read(s) failed but all {len(want)} open bets were identified"
        return list(found.values())
    except Exception as ex:
        WHY["prophetx"] = str(ex)[:100]
        return None


def _walk(bc, want, found, now):
    """Resolve open strike_ids to their game/market. Returns (complete, skipped).

    complete is False if ANY read failed, because an unresolved strike then has two possible
    explanations - its game has started, or we never read the market it sits in - and only the
    first is safe to tolerate. The caller blinds the venue when unresolved strikes remain and
    complete is False. A single bad read no longer aborts the whole walk, so one failure among
    dozens costs only the events it could not cover."""
    skipped = 0
    for lg in bc.PX_TOURNAMENTS:
            if not want - set(found):
                break
            try:
                evs = bc.px_events(lg)
            except Exception:
                skipped += 1      # this league is unread: completeness is lost, the walk continues
                continue
            for e in evs:
                if not want - set(found):
                    break
                try:
                    st = datetime.fromisoformat((e.get("scheduled") or "").replace("Z", "+00:00"))
                except Exception:
                    continue
                if not (now - timedelta(hours=12) <= st <= now + timedelta(days=8)):   # Oct 25: wider (was -8h/+3d)
                    continue
                try:
                    mks = bc.px_markets(e["event_id"])
                except Exception:
                    skipped += 1   # this event is unread: one bad call no longer aborts the walk
                    continue
                for mk in mks:
                    ty = (mk.get("type") or "").lower()
                    mtype = "moneyline" if "money" in ty else "spread" if ("spread" in ty or "handicap" in ty) else \
                        "total" if "total" in ty else None
                    if not mtype:
                        continue
                    for lv, _ln in bc.px_lines(mk):
                        for x in (lv if isinstance(lv, list) else [lv]):
                            sid = str(x.get("strike_id"))
                            if sid in want and sid not in found:
                                # Nov 12: keep the FULL scheduled timestamp, not only its date. ProphetX
                                # returns the event's exact start in `scheduled` - it is parsed into `st`
                                # twelve lines above to window the walk - and [:10] threw the time away.
                                # The tracker row then carried a date but no game_start, and clv_ledger's
                                # pending loop gates on game_start ("if not gs: continue"), so every
                                # ProphetX fill was skipped BEFORE a scoring attempt was recorded. That is
                                # why four graded losses sit at clv None with tries None.
                                # This is the venue's own scheduled time - a verified source, not a guess.
                                # Additive only: `date` is unchanged, so every existing reader is unaffected.
                                # Nov 13 (Peter, priority 2): record the LEAGUE. `lg` is the
                                # loop variable of this walk - the strike was found by reading
                                # that league's events - so the league is known here as a fact of
                                # how the record was obtained, not an inference from its name.
                                # It was simply never written down, and 100 ledger rows carry
                                # neither a league nor a game as a result, which makes them
                                # permanently unscoreable: a row with no league can never match a
                                # fixture. Optional field, so existing cached records stay valid.
                                found[sid] = {"book": "prophetx", "strike_id": sid, "game": e.get("name") or "", "date": (e.get("scheduled") or "")[:10],
                                              "start": e.get("scheduled") or "", "league": lg,
                                              "mtype": mtype, "label": x.get("name") or "", "flip": False}
    return skipped == 0, skipped


# ---------------------------------------------------------------- matching
def all_positions():
    """{book: [held sides] or None}"""
    return {"kalshi": kalshi_positions(), "prophetx": px_positions(), "polymarket_us": pmus_positions()}


def _same_game(h, teams, sport, start_utc):
    g = h.get("game") or ""
    if not g or not all(lm.toks(g, sport) & lm.toks(t, sport) for t in teams):
        return False
    if h.get("date") and start_utc:
        try:
            d = datetime.fromisoformat(start_utc.replace("Z", "+00:00")).astimezone(lm.ET).date()
            hd = datetime.fromisoformat(h["date"]).date()
            if abs((hd - d).days) > 1:
                return False
        except Exception:
            pass
    return True


# ---------------------------------------------------------------- Muse's tracker (Peter, Dec 6: "I want you to check tracker")
# Peter's open bets from Muse's Live Bet Tracker - every status PENDING row, whatever the book - so a bet the bot cannot
# read (Hard Rock) blocks the other side until it settles, not just for the 3-day manual-note window. The bot reads no
# Gmail: Claude copies the nightly export's PENDING rows (games and sides only, no stakes) to the private runner repo
# (holds/tracker_pending.json) and this reads that file through the registry credential. Matched by TEAM and date via
# conflict() below, like the venue positions, so "Jaguars @ Bears" and "Jacksonville vs Chicago: Spread" are one game.
# Unreadable -> None -> the run is blind and places nothing, exactly like an unreadable venue.
TRACKER_PATH = os.environ.get("TRACKER_HOLDS_PATH", "") or "holds/tracker_pending.json"


def tracker_rows_to_positions(rows):
    out = []
    for r in rows or []:
        bet, game = str(r.get("bet") or "").strip(), str(r.get("game") or "").strip()
        if not bet or not game:
            continue
        out.append({"book": "tracker", "game": game, "date": str(r.get("event_et") or "")[:10] or None,
                    "mtype": _mtype_from_text(bet), "label": bet, "flip": False, "venue": r.get("book") or ""})
    return out


def tracker_positions():
    try:
        import registry
        d, why = registry.read_json(TRACKER_PATH)
        if d is None or not isinstance(d.get("rows"), list):
            WHY["tracker"] = f"holds file unreadable ({why or 'no rows list'})"
            return None
        try:
            sent = datetime.fromisoformat(str(d.get("export_sent_utc")).replace("Z", "+00:00"))
            age = (datetime.now(sent.tzinfo) - sent).total_seconds() / 3600
            WHY["tracker_partial"] = f"{len(d['rows'])} open, export {age:.0f}h old" + (" - STALE" if age > 30 else "")
        except Exception:
            WHY["tracker_partial"] = f"{len(d['rows'])} open, export age unknown"
        out = tracker_rows_to_positions(d["rows"])
        out += claude_tracker_positions()
        return out
    except Exception as ex:
        WHY["tracker"] = f"{type(ex).__name__}: {str(ex)[:60]}"
        return None


CLAUDE_HOLDS_PATH = "holds/claude_open.json"


def claude_tracker_positions():
    """Dec 12 (Peter: "Muse tracker needs to be updated always" / "You have to update it"): the open bets of Claude's
    own Bet Tracker (rebuilt every few minutes from every exchange and the manual notes), read ALONGSIDE Muse's export.
    A union only ever adds holds; an unreadable file adds nothing and Muse's export still governs, exactly as before."""
    try:
        import registry
        d, _why = registry.read_json(CLAUDE_HOLDS_PATH)
        if not isinstance(d, dict) or not isinstance(d.get("rows"), list):
            WHY["tracker_partial"] = (WHY.get("tracker_partial") or "") + "; Claude tracker holds unreadable"
            return []
        try:
            t = datetime.fromisoformat(str(d.get("written_utc")).replace("Z", "+00:00"))
            age = (datetime.now(t.tzinfo) - t).total_seconds() / 3600
            WHY["tracker_partial"] = (WHY.get("tracker_partial") or "") + f"; Claude tracker {len(d['rows'])} open, {age:.1f}h old"
        except Exception:
            pass
        return tracker_rows_to_positions(d["rows"])
    except Exception:
        return []


def conflict(al, mtype, side, teams, held_by_book):
    """('duplicate'|'conflict', book) from open positions on Kalshi/ProphetX/Polymarket US, else None.
    Spread and moneyline on the same team count as the same play; opposite team = conflict. Totals only vs totals."""
    for book, held in held_by_book.items():
        for h in held or []:
            if not _same_game(h, teams, al["sport"], al.get("start_utc")):
                continue
            hm = h["mtype"]
            if mtype == "total" and hm == "total":
                lab = h["label"].lower()
                s = "OVER" if "over" in lab else "UNDER" if "under" in lab else None
                if s is None:
                    continue
                if h["flip"]:
                    s = "UNDER" if s == "OVER" else "OVER"
                return ("duplicate" if s == side else "conflict"), book
            if mtype in ("moneyline", "spread") and hm in ("moneyline", "spread"):
                t = lm.team_side(h["label"], list(teams), al["sport"])
                if t is None:
                    continue
                if h["flip"]:
                    t = 1 - t
                return ("duplicate" if t == side else "conflict"), book
    return None


def status_line(held_by_book):
    names = {"kalshi": "Kalshi", "prophetx": "ProphetX", "polymarket_us": "Polymarket US", "tracker": "Muse tracker"}
    return ", ".join(f"{names[b]} " + (("checked" + (f" ({WHY[b + '_partial']})" if WHY.get(b + "_partial") else ""))
                                        if v is not None else f"unavailable ({WHY.get(b, '?')})")
                     for b, v in held_by_book.items())
