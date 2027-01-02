#!/usr/bin/env python3
"""FORWARD EXECUTION EVIDENCE - CBB KALSHI UNDERDOGS and EXCHANGE MISPRICE (Dec 22, 2026; Peter: "Proceed with free
forward price and depth recording for both ... Include the 0-4h, 4-12h, 12-24h and 24h+ timing breakdown." Muse's ask:
was the price gettable at signal time, what depth rested at the quoted price).

RECORDING ONLY. Reads public / read-only books (Novig public catalog, Kalshi public API, ProphetX market data with the
read-only keys, Polymarket US public). Never places, changes or cancels anything; no paid data (no Odds API, no OddsPapi).
For every NEW qualifying signal it records, once, as soon as it sees it:
  - when it was checked (seconds after the alert) and the lead to the start (bucket 0-4h / 4-12h / 12-24h / 24h+)
  - the alert's price (raw and after fee) and pricing venue
  - per venue: best gettable price now, dollars available at the ALERT price or better, exact line or not
Series:
  CBB KALSHI UNDERDOGS - NCAAB, pricing book Kalshi, spread underdog (+points), moneylines excluded. GOVERNING = the
      first qualifying signal per game (the 43-game definition GPT reconciled); later qualifying signals on the same game
      (incl. the opposing side) are recorded too, flagged governing=False (the 48-game definition, tracked separately).
  EXCHANGE MISPRICE - a SENT sharp alert priced at an exchange (Kalshi / Novig / ProphetX / Polymarket US), edge >= +2%
      vs Pinnacle fair, pricing bettable.
LATE UNDER (Dec 24): new first qualifying Hard Rock Under with positive edge, Telegram only, paper only.
PUSH (Dec 22, Peter via Muse): a NEW Exchange Misprice signal in the 4-12h bucket, seen within 30 min of firing, also goes
to Telegram as a PAPER SIGNAL (Misprice) and as a VALUE LAB email for Muse's relay. Other buckets: recorded only.
Output: private registry muse_transfers/exec_evidence.json (Muse's drop-box). Public log: counts only.
"""
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import book_check as bc
import liquidity_monitor as lm
import sharp_monitor as sm

OUT = "muse_transfers/exec_evidence.json"
LOOKBACK_H = 3          # alerts first seen up to 3h after they were sent (lag is recorded, never hidden)
EXCH = ("prophetx", "novig", "kalshi", "polymarket_us", "polymarket.us")
# book_check's "polymarket" reader is Polymarket GLOBAL (not bettable from the US): recorded for reference, never counted.
# Polymarket US has no reader here, so a Polymarket-US-priced signal records its pricing venue as unread.
VENUE_KEY = {"kalshi": "kalshi", "novig": "novig", "prophetx": "prophetx"}
# Dec 22 (Peter via Muse): tonight's two 12-24h Misprice signals predate recording; record them ONCE as they stand when
# read, marked late_captured. Named by alert time; no backfill of anything else.
LATE_CAPTURE = {"2026-12-22T00:21:26Z", "2026-12-22T05:22:08Z"}


def ts(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        return None


def bucket(lead_h):
    return None if lead_h is None else "0-4h" if lead_h < 4 else "4-12h" if lead_h < 12 else "12-24h" if lead_h < 24 else "24h+"


def is_cbb_dog(a):
    bet = str(a.get("bet") or "")
    return (a.get("sport") == "NCAAB" and str(a.get("book_key") or "").lower() == "kalshi"
            and bool(re.search(r"\s\+\d", bet)) and "ML" not in bet)


def is_misprice(a):
    try:
        edge = float(a.get("edge_pct"))
    except (TypeError, ValueError):
        return False
    return (bool(a.get("sent_to_phone")) and str(a.get("book_key") or "").lower() in EXCH and edge >= 2
            and a.get("pricing_bettable") is not False)


def game_key(a):
    st = ts(a.get("start_utc"))
    return f"{a.get('sport')}|{' '.join(sorted(lm.toks(a.get('game') or '', a.get('sport'))))}|{st.date() if st else ''}"


def nba_reversals(alerts):
    """Jan 1, 2027 (Peter: "Ok let me know"): NBA REVERSAL, paper only. NBA game totals with both pricing flags; when a fixture's SECOND
    alert is the other side of its first, bet against that second alert: same number, at its recorded fade price after fees.
    Yields (the second alert, the faded bet written as an alert). One per fixture. Nothing here bets or messages him."""
    games = {}
    for a in sorted((a for a in alerts if isinstance(a, dict)), key=lambda a: str(a.get("alert_utc") or "")):
        side = str(a.get("bet") or "").split(" ")[0].lower()
        if (a.get("sport") == "NBA" and a.get("kind") == "tot" and a.get("pricing_bettable") is True and a.get("executable_book") is True
                and side in ("over", "under") and str(a.get("alert_utc") or "") < str(a.get("start_utc") or "")):
            games.setdefault((a.get("game"), a["start_utc"]), []).append((side, a))
    for v in games.values():
        if len(v) < 2 or v[0][0] == v[1][0]:
            continue
        side, a = v[1]
        if a.get("fade_price_after_fee") is None or a.get("fade_price") is None or a.get("fade_point") is None:
            continue
        other = "Under" if side == "over" else "Over"
        yield a, dict(a, bet=f"{other} {float(a['fade_point']):g} ({a['fade_price']:+.0f})", price=a["fade_price"], book_key=a.get("fade_book"),
                      price_after_fee=a["fade_price_after_fee"], edge_pct=None, sent_to_phone=False, fades=a["bet"],
                      result={"W": "L", "L": "W", "P": "P"}.get(a.get("result")))


def select(alerts, now, store):
    """New qualifying signals: [(series, alert, governing)] in alert order."""
    seen_games = {r["game_key"] for r in store.values() if r.get("series") == "CBB KALSHI UNDERDOGS"}
    out = []
    for a in sorted((a for a in alerts if isinstance(a, dict)), key=lambda a: str(a.get("alert_utc") or "")):
        t, st = ts(a.get("alert_utc")), ts(a.get("start_utc"))
        late = str(a.get("alert_utc")) in LATE_CAPTURE
        if not t or not st or st <= now or (t < now - timedelta(hours=LOOKBACK_H) and not late):
            continue
        for series, ok in (("CBB KALSHI UNDERDOGS", is_cbb_dog(a)), ("EXCHANGE MISPRICE", is_misprice(a))):
            if not ok:
                continue
            k = f"{series}|{a.get('alert_utc')}|{a.get('game')}|{a.get('bet')}"
            if k in store:
                continue
            gov = True
            if series == "CBB KALSHI UNDERDOGS":
                # governing = the FIRST sharp signal on this game + market (any book, any side) - the 43-game rule
                gk = game_key(a)
                earlier = any(isinstance(b, dict) and str(b.get("alert_utc") or "") < str(a.get("alert_utc") or "")
                              and b.get("kind") == a.get("kind") and game_key(b) == gk for b in alerts)
                gov = not earlier and gk not in seen_games
                seen_games.add(gk)
            out.append((series, a, gov, k))
    for a, bet in nba_reversals(alerts):
        t, st, k = ts(a["alert_utc"]), ts(a["start_utc"]), f"NBA REVERSAL|{a['alert_utc']}|{a['game']}|{bet['bet']}"
        if st > now and t >= now - timedelta(hours=LOOKBACK_H) and k not in store:
            out.append(("NBA REVERSAL", bet, True, k))
    return out


def evidence(a, books):
    """Venue readings for one alert (books: {venue: book_check result})."""
    pv = VENUE_KEY.get(str(a.get("book_key") or "").lower())
    keep = ("status", "best_price_american", "dollars_at_best", "dollars_at_alert_price_or_better", "exact_line")
    per = {b: {k: r.get(k) for k in keep if k in r} | {"line": r.get("line", r.get("novig_line", r.get("prophetx_line")))}
           for b, r in books.items()}
    p = per.get(pv) or {}
    return {"pricing_venue": pv, "pricing_venue_reading": p, "venues": per,
            "gettable_at_alert_price_on_pricing_venue": (p.get("status") == "ok" and bool(p.get("exact_line"))
                                                         and (p.get("dollars_at_alert_price_or_better") or 0) > 0),
            "dollars_at_alert_price_all_exact_venues": round(sum(r.get("dollars_at_alert_price_or_better") or 0
                                                                 for b, r in per.items() if r.get("status") == "ok"
                                                                 and r.get("exact_line") and b != "polymarket"))}


LEVEL_PRICE = {"novig": "american", "kalshi": "american", "prophetx": "american_after_fee"}   # each reader's AFTER-FEE price
PRICE_TOL = 0.006      # decimal odds: American prices are whole numbers, so the same price can differ by rounding


def at_or_better(best, net):
    """Dec 24 fix: compare decimals after fees. American numbers do not order across even money (-100 IS +100), and an
    alert's raw price must not be compared with a book's after-fee price."""
    try:
        return _dec(best) >= _dec(net) - PRICE_TOL
    except (TypeError, ValueError, ZeroDivisionError):
        return False


def fix_dollars(books, net):
    """Dollars at the alert's AFTER-FEE price or better, recounted from each book's own ladder."""
    for b, r in books.items():
        k = LEVEL_PRICE.get(b)
        if net is None or not k or r.get("status") != "ok" or not isinstance(r.get("buy_levels"), list):
            continue
        cost = (lambda v: sm.net(v, "novig")) if b == "novig" else (lambda v: v)      # Dec 28: Novig's reader shows raw prices
        r["dollars_at_alert_price_or_better"] = round(sum(x.get("dollars") or 0 for x in r["buy_levels"]
                                                          if at_or_better(cost(x.get(k)), net)))
    return books


def correct_old(r):
    """Records written before the Dec 24 fix kept no ladder: the best level alone is recounted (a floor on the money)."""
    if r.get("price_basis"):
        return False
    r["price_basis"] = "after-fee, corrected Dec 24 from the best level only (money is a floor)"
    net = r.get("alert_price_after_fee") if r.get("alert_price_after_fee") is not None else r.get("alert_price")
    for b, v in list((r.get("venues") or {}).items()) + [(r.get("pricing_venue"), r.get("pricing_venue_reading") or {})]:
        if b in LEVEL_PRICE and v.get("status") == "ok" and at_or_better(v.get("best_price_american"), net):
            v["dollars_at_alert_price_or_better"] = max(v.get("dollars_at_alert_price_or_better") or 0, v.get("dollars_at_best") or 0)
    p = r.get("pricing_venue_reading") or {}
    r["gettable_at_alert_price_on_pricing_venue"] = bool(p.get("status") == "ok" and p.get("exact_line")
                                                         and (p.get("dollars_at_alert_price_or_better") or 0) > 0)
    r["dollars_at_alert_price_all_exact_venues"] = round(sum(v.get("dollars_at_alert_price_or_better") or 0
        for b, v in (r.get("venues") or {}).items() if b != "polymarket" and v.get("status") == "ok" and v.get("exact_line")))
    return True


def name_novig_sides(evs, by_event):
    """Dec 24: Novig names a side by a short code ('NU +2.5', 'CMU -3.5'); codes our reader cannot match made a listed market
    read "not on Novig". Novig lists the HOME team's outcome first. That order is used ONLY for a market where a code is not
    recognised, and only when every recognised market on this same board obeys it (30+ markets, no exception) - otherwise nothing
    is renamed and the market stays unread. Never guesses a side. Returns (renamed, recognised, exceptions)."""
    rows, good, bad = [], 0, 0
    for e in evs:
        lg = lm.N_LEAGUE.get((e.get("league") or "").upper().strip())
        teams = lm.split_teams(e.get("description") or "") if lg else None
        for mk in (by_event.get(e.get("eventId")) or []) if teams else []:
            outs = mk.get("outcomes") or []
            if bc.N_MKT.get((mk.get("marketType") or "").upper()) not in ("spread", "moneyline") or len(outs) != 2:
                continue
            s = [lm.team_side(o.get("name") or "", teams, lg) for o in outs]
            if None in s or s[0] == s[1]:
                rows.append((outs, teams))
            elif s == [1, 0]:
                good += 1
            else:
                bad += 1
    if bad or good < 30:
        return 0, good, bad
    for outs, teams in rows:
        for o, tm in zip(outs, (teams[1], teams[0])):
            n = lm.signed_num(o.get("name") or "")
            o["name"] = tm + (f" {n:+g}" if n is not None else "")
    return len(rows), good, bad


def check(a, novig):
    teams = lm.split_teams(a.get("game") or "")
    al = {"sport": a.get("sport"), "game": a.get("game"), "bet": a.get("bet"), "start_utc": a.get("start_utc"),
          "sent_et": ts(a["alert_utc"]).astimezone(lm.ET).strftime("%Y-%m-%d %H:%M"), "book": a.get("book_key")}
    mt, sd, ln, pr = bc.parse_bet(al["bet"], teams, al["sport"]) if teams else (None, None, None, None)
    books = {}
    try:
        books["novig"] = bc.check_alert(al, *novig) if novig else {"status": "novig catalog unavailable"}
    except Exception as ex:
        books["novig"] = {"status": f"error: {type(ex).__name__}"}
    for name, fn in (("kalshi", bc.kalshi_check), ("prophetx", bc.px_check), ("polymarket", bc.pm_check)):
        try:
            books[name] = fn(al, mt, sd, ln, pr, teams) if (mt and sd is not None) else {"status": "bet_not_mapped"}
        except Exception as ex:
            books[name] = {"status": f"error: {type(ex).__name__}"}
    return fix_dollars(books, a.get("price_after_fee") if a.get("price_after_fee") is not None else a.get("price"))


def record(series, a, gov, now, books):
    t, st = ts(a["alert_utc"]), ts(a["start_utc"])
    lead_h = round((st - t).total_seconds() / 3600, 2)
    return {"series": series, "governing": gov, "alert_utc": a["alert_utc"], "checked_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "lag_s": round((now - t).total_seconds()), "start_utc": a["start_utc"], "lead_h": lead_h, "lead_bucket": bucket(lead_h),
            "sport": a.get("sport"), "game": a.get("game"), "game_key": game_key(a), "bet": a.get("bet"),
            "alert_price": a.get("price"), "alert_price_after_fee": a.get("price_after_fee"), "edge_pct": a.get("edge_pct"),
            "quote_age_s": a.get("book_quote_age_s"), "sent_to_phone": bool(a.get("sent_to_phone")),
            **evidence(a, books), "result": None, "price_basis": "after-fee",
            **({"fades": a["fades"]} if a.get("fades") else {}),
            **({"late_captured": True} if str(a["alert_utc"]) in LATE_CAPTURE else {})}


PUSH_BUCKET = "4-12h"
PUSH_MAX_LAG_S = 30 * 60
VALUE_LAB_TO = "pgoranites+bets@gmail.com"


def _dec(am):
    am = float(am)
    return 1 + am / 100 if am > 0 else 1 + 100 / abs(am)


def bot_on():
    """Dec 24: may the MISPRICE bot send real orders now? The same switches misprice_live.why_off() reads, plus the lock file.
    Used only to word the alert - the bot's own Telegram says what it actually did."""
    import os
    try:
        lock = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "LIVE_ONLY_LANE")).read().strip().lower()
    except OSError:
        return False
    return lock == "misprice" and all((os.environ.get(v) or "").strip().lower() == "on" for v in (
        "EXEC_LIVE", "EXEC_MISPRICE_LIVE", "EXEC_NOVIG_SUBMIT", "EXEC_UNIT_LEDGER"))


def push_text(r):
    """Dec 22 (Peter: "Go"): the MISPRICE alert tells him exactly what to do - venue, the take-it-at-or-better price
    (implied % as the venue shows it, plus American, raw and after fee), Pinnacle's fair price and the edge, the money
    available at the price, then game, start and lead. Paper signal; manual only."""
    p = r.get("pricing_venue_reading") or {}
    st = ts(r["start_utc"]).astimezone(lm.ET).strftime("%a %-I:%M %p ET")
    raw = r.get("alert_price")
    net = r.get("alert_price_after_fee") if r.get("alert_price_after_fee") is not None else raw
    venue = {"kalshi": "Kalshi", "novig": "Novig", "prophetx": "ProphetX"}.get(r.get("pricing_venue") or "",
                                                                             str(r.get("pricing_venue") or "?"))
    pct = 100 / _dec(raw) if raw is not None else None
    take = (f"Take it at {pct:.1f}% or lower ({int(raw):+d} or better" + (f", {int(net):+d} after fee" if net != raw else "")
            + ") - don't chase worse") if pct is not None else "price unknown"
    try:
        edge = float(r.get("edge_pct"))
        fair = 100 * (1 + edge / 100) / _dec(net)
        fair_s = f"Pinnacle fair: {fair:.1f}% -> edge {edge:+.1f}%"
    except (TypeError, ValueError):
        fair_s = "Pinnacle fair: n/a"
    money = (f"Money at that price: ${p['dollars_at_alert_price_or_better']:,.0f}"
             if p.get("status") == "ok" and p.get("exact_line") and p.get("dollars_at_alert_price_or_better") is not None
             else f"Money at that price: not read ({p.get('status') or 'venue not readable'})")
    on = bot_on()
    return (f"MISPRICE ({r['lead_bucket']})" + (" - WAIT FOR THE BOT\n" if on else " - PAPER\n") +
            f"Bet: {r['bet'].split(' (')[0]} on {venue}\n"
            f"{take}\n"
            f"{fair_s}\n"
            f"{money}\n"
            f"{r['game']} ({r['sport']}) - {st}, {r['lead_h']:.1f}h out\n"
            + "".join(f"{x}\n" for x in r.get("bot_lines") or [] if not (on and x.startswith("PLAY MANUAL")))
            + ("Do not bet it yet. The bot is trying Novig now; its next message says BOT HAS IT or PLAY MANUAL." if on
               else "Manual only - the bot places nothing."))


GAME_LINE = re.compile(r"^.+ @ .+ \(.+\) - .+ ET\b")


def game_first(text):
    """Dec 31 (Peter: "Can you put the game on the top line"): the game line moves to the top; every other line keeps its order."""
    rows = text.split("\n")
    i = next((i for i, x in enumerate(rows) if GAME_LINE.match(x)), 0)
    return "\n".join([rows[i], *rows[:i], *rows[i + 1:]])


def telegram_only(text):
    import os
    import urllib.request
    text = game_first(text)
    tg = False
    tok, chat = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip(), (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if tok and chat:
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
                                         data=json.dumps({"chat_id": chat, "text": text[:3500]}).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                tg = resp.status == 200
        except Exception:
            tg = False
    return tg


# Peter, Dec 24: LATE UNDER is a separate paper notification, no lead bucket filter.
LATE_UNDER_FROM = "2026-12-24T13:46:17Z"
# Jan 2, 2027 (Peter: "Ok do it"): only plays with an edge UNDER this go to his phone (35-11 +44.3%); 1% and up (35-29 +4.2%, last 50
# flat) is paper, still graded by last50_report. Found looking back: the forward record of each group decides.
LATE_UNDER_PHONE_BELOW = 1.0


# Jan 1, 2027 (Peter: "Do it name it college overs"): the LATE UNDER layout for college basketball Overs. His hands only.
COLLEGE_OVER_FROM = "2027-01-01T14:44:00Z"


def hr_now(a, path="odds_screen.json", side="Under"):
    """Hard Rock's Under (or Over) on the newest odds screen: {"line", "price", "read_utc"}, or None when it is not shown."""
    try:
        s = json.load(open(path))
        for g in s.get("games") or []:
            if f"{g.get('away')} @ {g.get('home')}" == a.get("game") and str(g.get("start"))[:10] == str(a.get("start_utc"))[:10]:
                q = (((g.get("books") or {}).get("hardrockbet") or {}).get("t") or {}).get(side)
                return {"line": float(q[0]), "price": float(q[1]), "read_utc": s.get("updated_utc")} if q else None
    except Exception:
        pass
    return None


def late_under_text(a, edge, odds, h="read", name="LATE UNDER - PLAY MANUAL", side="Under"):
    """Dec 24 (Peter: "yes"): the MISPRICE layout - the bet, the price to take, Pinnacle's fair, is it still there."""
    h = hr_now(a, side=side) if h == "read" else h
    play = a["bet"].split(" (")[0]
    m = re.search(r"[\d.]+", play)
    line = float(m.group()) if m else None
    fair = (1 + edge / 100) / _dec(odds)
    fair_am = round(-100 * fair / (1 - fair)) if fair >= 0.5 else round(100 * (1 - fair) / fair)
    if not h or line is None:
        now_s = "Hard Rock now: not on the screen - check before betting"
    else:
        rd = ts(h.get("read_utc"))
        there = (h["line"] > line if side == "Under" else h["line"] < line) or (h["line"] == line and _dec(h["price"]) >= _dec(odds) - PRICE_TOL)
        now_s = (f"Hard Rock now: {side} {h['line']:g} ({h['price']:+.0f})" + (f" at {rd.astimezone(lm.ET):%-I:%M %p}" if rd else "")
                 + (" - check it, these can go in minutes" if there else " - MOVED, skip unless it comes back"))
    at, st = ts(a["alert_utc"]), ts(a["start_utc"])
    return (f"{name}\n"
            f"Bet: {play} at Hard Rock\n"
            f"Take it at {odds:+.0f} or better - don't chase worse\n"
            f"Pinnacle fair: {fair_am:+d} ({100 * fair:.1f}%) -> edge {edge:+.1f}%\n"
            f"{now_s}\n"
            f"{a['game']} ({a.get('sport') or '?'}) - {st.astimezone(lm.ET):%a %-I:%M %p ET}, {(st - at).total_seconds() / 3600:.1f}h out\n"
            f"You put this one in - the bot places nothing.")


def late_under_notes(alerts, now):
    for key, a, edge, odds in late_under_plays(alerts, now):
        yield key, late_under_text(a, edge, odds)


def late_under_plays(alerts, now):
    import math
    seen = set()
    for a in sorted((x for x in alerts if isinstance(x, dict)), key=lambda x: str(x.get("alert_utc") or "")):
        if a.get("kind") != "tot" or not a.get("game") or a.get("pricing_bettable") is not True or a.get("executable_book") is not True:
            continue
        at, start = ts(a.get("alert_utc")), ts(a.get("start_utc"))
        if not at or not start or not at.tzinfo or not start.tzinfo or at >= start or at > now:
            continue
        # Match steam_paper.gm_key and claim BEFORE filtering venue, side or EV.
        key = f"{a['game']}|{str(a['start_utc'])[:10]}|tot"
        if key in seen:
            continue
        seen.add(key)
        if (at < ts(LATE_UNDER_FROM) or now >= start or (now-at).total_seconds() > PUSH_MAX_LAG_S
                or a.get("result") or a.get("book_key") != "hardrockbet"
                or not str(a.get("bet") or "").lower().startswith("under ")):
            continue
        try:
            edge, odds = float(a["edge_pct"]), float(a["price_after_fee"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(edge) and edge > 0 and math.isfinite(odds) and abs(odds) >= 100):
            continue
        yield key, a, edge, odds


def college_over(a):
    """(edge, odds) when this alert is a COLLEGE OVERS play: NCAAB game total, Over, priced at Hard Rock better than Pinnacle's
    fair, before the start; else None. last50_report.college_over_rows grades with this same test."""
    import math
    if (a.get("kind") != "tot" or a.get("sport") != "NCAAB" or not a.get("game") or a.get("book_key") != "hardrockbet"
            or a.get("pricing_bettable") is False or not str(a.get("bet") or "").lower().startswith("over ")
            or not str(a.get("alert_utc") or "") < str(a.get("start_utc") or "")):
        return None
    try:
        edge, odds = float(a["edge_pct"]), float(a["price_after_fee"])
    except (KeyError, TypeError, ValueError):
        return None
    return (edge, odds) if math.isfinite(edge) and edge > 0 and math.isfinite(odds) and abs(odds) >= 100 else None


def college_over_plays(alerts, now):
    """The first COLLEGE OVERS alert of each game, when it is new enough to send."""
    seen = set()
    for a in sorted((x for x in alerts if isinstance(x, dict)), key=lambda x: str(x.get("alert_utc") or "")):
        q, at, start = college_over(a), ts(a.get("alert_utc")), ts(a.get("start_utc"))
        if not q or not at or not start or at > now:
            continue
        key = f"{a['game']}|{str(a['start_utc'])[:10]}|tot"
        if key in seen:
            continue
        seen.add(key)
        if at < ts(COLLEGE_OVER_FROM) or now >= start or (now - at).total_seconds() > PUSH_MAX_LAG_S or a.get("result"):
            continue
        yield key, a, *q


def notify_late_unders(alerts, now, store, registry):
    return notify_manual(store, registry, "LATE UNDER", "late_under_telegram",
                         {k: (a, late_under_text(a, e, o)) for k, a, e, o in late_under_plays(alerts, now) if e < LATE_UNDER_PHONE_BELOW})


def notify_college_overs(alerts, now, store, registry):
    """Never the other side of a LATE UNDER already sent on the same game."""
    under = store.get("late_under_telegram") or {}
    return notify_manual(store, registry, "COLLEGE OVERS", "college_over_telegram",
                         {k: (a, late_under_text(a, e, o, name="COLLEGE OVERS - PLAY MANUAL", side="Over"))
                          for k, a, e, o in college_over_plays(alerts, now) if k not in under})


def manual_note(note, a):
    """The finished message. PLAY MANUAL = something to bet now: the best value on any book, or Hard Rock's own alert price still
    up (the price these records are built on). Neither = NO PLAY, so the headline never asks for a bet that is gone."""
    import best_line
    full = best_line.add(note, a)
    if "BEST CHOICE: PASS" not in full and "BEST CHOICE: no book" not in full:
        return full.replace("PLAY MANUAL", "NO PLAY, THE PRICE IS GONE", 1) if "BEST CHOICE" not in full and " - MOVED" in full else full
    if " - MOVED" in full or "not on the screen" in full:
        return full.replace("PLAY MANUAL", "NO PLAY, THE PRICE IS GONE", 1)
    head, _, rest = note.partition("\n")
    return f"{head}\nBEST CHOICE: {a['bet'].split(' (')[0]} on Hard Rock\n\n{rest}"


def notify_manual(store, registry, label, field, notes):
    now = datetime.now(timezone.utc)
    sent = store.setdefault(field, {})
    ok = True
    for key, (a, note) in notes.items():
        if key in sent:
            continue
        # Reserve before sending so retries cannot replay a notification.
        sent[key] = {"at": now.isoformat(), "delivered": None}
        if not registry.put_json(OUT, store, message=f"reserve {label} notice"):
            del sent[key]
            return False
        sent[key]["delivered"] = telegram_only(manual_note(note, a))   # Dec 31 (Peter): the best value to take, first
        print(f"{label} Telegram:", "sent" if sent[key]["delivered"] else "delivery failed")
        ok = ok and sent[key]["delivered"]
    print(f"{label} Telegram enabled: {len(notes)} recent qualifying fixture(s)")
    return ok


def push(r):
    """Telegram (Misprice channel reopened by Peter, Dec 22 - TELEGRAM_OFF still silences every other sender) and a
    VALUE LAB email for Muse's WhatsApp relay. Returns (telegram_ok, email_ok)."""
    import os
    import smtplib
    from email.mime.text import MIMEText
    text = push_text(r)
    tg = telegram_only(text)
    em = False
    user = (os.environ.get("GMAIL_ADDRESS") or "").strip()
    pw = (os.environ.get("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    if user and pw:
        try:
            m = MIMEText(text + "\n\nEpaminondas Goranites\nSent by Claude", "plain", "utf-8")
            m["Subject"] = f"VALUE LAB - MISPRICE: {r['bet']} ({r['sport']}, 4-12h)"
            m["From"], m["To"] = user, VALUE_LAB_TO
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as sv:
                sv.login(user, pw)
                sv.sendmail(user, [VALUE_LAB_TO], m.as_string())
            em = True
        except Exception:
            em = False
    return tg, em


def grade(store, alerts):
    """Copy the feed's own result onto recorded signals once they settle (no new grading logic)."""
    by = {(str(a.get("alert_utc")), a.get("game"), a.get("bet")): a.get("result") for a in alerts if isinstance(a, dict)}
    n = 0
    for r in store.values():
        if r.get("result") is None:
            res = by.get((r["alert_utc"], r["game"], r.get("fades") or r["bet"]))
            if r.get("fades"):
                res = {"W": "L", "L": "W", "P": "P"}.get(res)
            if res in ("W", "L", "P"):
                r["result"] = res
                n += 1
    return n


def main():
    import registry
    now = datetime.now(timezone.utc)
    try:
        d = json.load(open("alerts.json"))
        alerts = d.get("alerts") if isinstance(d, dict) else d
    except Exception as ex:
        print(f"alerts.json unreadable ({type(ex).__name__}) - nothing recorded")
        return 1
    store, why = registry.read_json(OUT)
    if not isinstance(store, dict):
        if why != "http 404":
            print(f"evidence store unreadable ({why}) - nothing written")
            return 1
        store = {}
    recs = store.setdefault("records", {})
    late_ok = notify_late_unders(alerts, now, store, registry)
    late_ok = notify_college_overs(alerts, now, store, registry) and late_ok
    todo = select(alerts, now, recs)
    novig = None
    if todo:
        lo = int(now.timestamp() * 1000)
        hi = int(max(ts(a["start_utc"]) for _, a, _, _ in todo).timestamp() * 1000) + 6 * 3600 * 1000   # Novig may list a later start than the feed; a +1ms window dropped the game
        try:
            evs, mks = bc.novig_catalog(lo, hi)
            by_ev = {}
            for mk in mks:
                by_ev.setdefault(mk.get("eventId"), []).append(mk)
            name_novig_sides(evs, by_ev)
            novig = ({e["eventId"]: e for e in evs}, by_ev)
        except Exception as ex:
            print(f"Novig catalog failed ({type(ex).__name__})")
    t0 = time.time()
    for series, a, gov, k in todo:
        if time.time() - t0 > 420:
            print("time budget reached - the rest are recorded next run (their lag will show it)")
            break
        recs[k] = record(series, a, gov, now, check(a, novig))
        r = recs[k]
        if series == "EXCHANGE MISPRICE" and r["lead_bucket"] == PUSH_BUCKET and r["lag_s"] <= PUSH_MAX_LAG_S:
            try:   # Dec 24 (Peter): his $200 size, the hook price if the line is gone, and Hard Rock as a manual play
                import misprice_paper
                try:
                    scr = json.load(open("odds_screen.json"))
                except Exception:
                    scr = None
                r["bot_lines"] = misprice_paper.extra_lines(a, scr)
            except Exception as ex:
                print(f"MISPRICE extra lines skipped ({type(ex).__name__}) - the alert still goes")
            r["pushed_telegram"], r["pushed_email"] = push(r)   # every bucket is RECORDED; only 4-12h is pushed
    fixed = sum(correct_old(r) for r in recs.values())
    if fixed:
        print(f"corrected {fixed} earlier record(s) to the after-fee comparison")
    graded = grade(recs, alerts)
    store["spec"] = __doc__.split("Output:")[0].strip()
    store["updated_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    ok = registry.put_json(OUT, store, message="execution evidence")
    ser = {}
    for r in recs.values():
        ser.setdefault(r["series"], [0, 0])
        ser[r["series"]][0] += 1
        ser[r["series"]][1] += 1 if r.get("gettable_at_alert_price_on_pricing_venue") else 0
    print(f"exec-evidence: {len(todo)} new signal(s), {graded} newly graded; totals (recorded, gettable on pricing venue) "
          f"{ser}; write {'ok' if ok else 'FAILED'}")
    return 0 if ok and late_ok else 1


def test_college_over():
    """One labelled TEST message through the real COLLEGE OVERS text and sender. Records nothing."""
    n = ts(COLLEGE_OVER_FROM) + timedelta(hours=1)
    a = {"kind": "tot", "game": "TEST Away @ TEST Home", "sport": "NCAAB", "pricing_bettable": True, "book_key": "hardrockbet",
         "alert_utc": n.strftime("%Y-%m-%dT%H:%M:%SZ"), "start_utc": (n + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "bet": "Over 148 (-110)", "price_after_fee": -110, "edge_pct": 2.0}
    v = [late_under_text(x, e, o, name="COLLEGE OVERS - PLAY MANUAL", side="Over") for _, x, e, o in college_over_plays([a], n)]
    ok = len(v) == 1 and telegram_only("TEST ONLY - NOT A REAL GAME, NOT A BET\n\n" + v[0])
    print("COLLEGE OVERS test message " + ("delivered" if ok else "NOT DELIVERED"))
    return 0 if ok else 1


def test_late_under():
    """One labelled TEST message through the real LATE UNDER text and sender. Records nothing."""
    n = ts(LATE_UNDER_FROM) + timedelta(hours=1)
    a = {"kind": "tot", "game": "TEST Away @ TEST Home", "sport": "NCAAB", "pricing_bettable": True, "executable_book": True, "book_key": "hardrockbet",
         "alert_utc": n.strftime("%Y-%m-%dT%H:%M:%SZ"), "start_utc": (n + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "bet": "Under 148 (-110)", "price_after_fee": -110, "edge_pct": 2.0}
    note = dict(late_under_notes([a], n))
    ok = len(note) == 1 and telegram_only("TEST ONLY - NOT A REAL GAME, NOT A BET\n\n" + list(note.values())[0])
    print("LATE UNDER test message " + ("delivered" if ok else "NOT DELIVERED"))
    return 0 if ok else 1


if __name__ == "__main__":
    if "--test-college-over" in sys.argv:
        sys.exit(test_college_over())
    if "--test-late-under" in sys.argv:
        sys.exit(test_late_under())
    sys.exit(main())
