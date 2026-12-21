#!/usr/bin/env python3
"""
TWIN MONEY - NFL, PAPER ONLY (Dec 20, 2026; Peter: "send me the alert on telegram 50k 25k" / "Let's name it something").

Rule (LOCKED Dec 20 - Peter "Yes"): an NFL pregame side gets $50k+ of new money on one exchange AND $25k+ on a second
exchange (same game, same market, same side and line, the liquidity monitor's own matching). FIRST alert per game
only. A MONEYLINE signal is played as the SAME TEAM'S SPREAD (Peter: "I dont want big moneyline favorites"): the alert
gives the Kalshi spread line nearest even money and its real after-fee price, and that price is what gets graded.
Spreads and totals are played as signalled.

Replay Oct 22 - Dec 19, first alert per game, moneylines as spreads (-110 assumed for those): spread bets 32, 22-10,
+32.2% +/- 15.8. NOT proven: small, and this version was chosen after seeing the data.

What it does after each liquidity-monitor run (its own step, continue-on-error): reads this run's liquidity/alerts.json,
finds newly completed TWIN MONEY sides, sends one PAPER ONLY note to Telegram (+ ntfy copy), and logs each fire to the
private registry (twin/fired.json) with price and venue so it can be graded on ROI. No order path; nothing here can
place a bet. Public log: counts only.
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import liquidity_monitor as lm

LEAGUE = "NFL"
MIN_EACH = 25e3        # an exchange counts at $25k+ of new money in one alert
MIN_TOP = 50e3         # ... and one of the two must have $50k+
FRESH_S = 30 * 60
# Dec 20 (Peter: "Telegram me twin 12-24"): Telegram only for the FIRST TWIN on a game whose first new money on that side
# came 12-24 hours before kickoff (fixed replay: 54 bets, 41-13, +12.3% +/- 9.0, both halves positive - a lead found
# after looking at the data, NOT proven). Every other TWIN is still logged and graded, silently.
PUSH_LEAD_H = (12.0, 24.0)      # only a side completed in the last 30 minutes alerts (older completions are logged silently)
LOOKBACK_S = 8 * 86400   # Dec 20 (Peter: "see if the alerts came days before") - a full NFL week
FIRED = "twin/fired.json"
REPLAY = ("Replay (fixed Dec 20): first TWIN per game with first money 12-24h before kickoff: 54 bets, 41-13, "
          "+12.3% ± 9.0 at the signal price, both halves positive - found after looking at the data, NOT proven.")
SPREAD_SERIES = "KXNFLSPREAD"


def ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def american(p):
    if not p or not 0 < p < 1:
        return "—"
    return f"{-100 * p / (1 - p):.0f}" if p >= 0.5 else f"+{100 * (1 - p) / p:.0f}"


def as_index(a):
    """Alerts store a moneyline/spread side as the team NAME as each venue spells it ('Tampa Bay' on Kalshi, 'Tampa Bay
    Buccaneers' on Novig). Comparing names letter for letter never matched Kalshi with another exchange (Dec 20 bug:
    the first replay and the first live checker both under-counted). Return a copy with the side as the index (0/1)
    into the alert's own teams, which is what the monitor's same_side() compares; None when it cannot be resolved."""
    s = a.get("side")
    if a.get("market") == "total" or isinstance(s, int):
        return a
    t = lm.team_side(str(s), list(a.get("teams") or []), a.get("league")) if a.get("teams") else None
    if t is None:
        return None
    b = dict(a)
    b["side"] = t
    return b


def candidates(alerts, now_s):
    """NFL pregame alerts of $25k+ new money from the last 48 hours, oldest first (sides as team indexes)."""
    out = []
    for a in alerts:
        a = as_index(a) if a.get("league") == LEAGUE else None
        if a is None:
            continue
        if a.get("league") != LEAGUE or a.get("artifact") or not a.get("teams") or a.get("side") is None:
            continue
        t, st = ts(a.get("alerted_utc")), ts(a.get("start_utc"))
        if t is None or st is None or t >= st or st <= now_s or now_s - t > LOOKBACK_S:
            continue
        if (a.get("new_money") or 0) < MIN_EACH:
            continue
        out.append(a)
    return sorted(out, key=lambda a: a["alerted_utc"])


def completions(alerts):
    """Each side whose per-exchange new money reached $50k on one exchange and $25k on another: the alert that
    completed it, plus the per-exchange maximums at that moment."""
    groups = []
    for a in alerts:
        for g in groups:
            r = g["rep"]
            if r["market"] != a["market"]:
                continue
            how = lm.same_game(r, a)
            if how and lm.same_side(r, a, how):
                g["rows"].append(a)
                break
        else:
            groups.append({"rep": a, "rows": [a]})
    out = []
    for g in groups:
        best = {}
        for i, a in enumerate(g["rows"]):
            best[a["book"]] = max(best.get(a["book"], 0.0), a["new_money"])
            vals = sorted(best.values(), reverse=True)
            if len(vals) >= 2 and vals[0] >= MIN_TOP and vals[1] >= MIN_EACH:
                # Dec 20 (Peter): say how many new-money alerts this side has had, and what the OTHER side has had
                upto = a["alerted_utc"]
                mine = g["rows"][:i + 1]
                opp = [x for h in groups if h is not g and opposite(g["rep"], h["rep"])
                       for x in h["rows"] if x["alerted_utc"] <= upto]
                tally = lambda rows: {b: round(sum(x["new_money"] for x in rows if x["book"] == b))
                                      for b in sorted({x["book"] for x in rows})}
                out.append({"rep": g["rep"], "at": a, "books": dict(best), "n_alerts": len(mine),
                            "first_utc": mine[0]["alerted_utc"],
                            "side_usd": tally(mine), "other_n": len(opp), "other_usd": tally(opp),
                            "other_label": (opp[-1].get("side_label") if opp else None)})
                break
    return out


def opposite(a, b):
    """b is the other side of a's market (spreads: the mirrored line; totals: the same total)."""
    if a["market"] != b["market"]:
        return False
    how = lm.same_game(a, b)
    if not how or lm.same_side(a, b, how, check_line=False):
        return False
    if a["market"] in ("spread", "total"):
        la, lb = a.get("line"), b.get("line")
        if la is None or lb is None:
            return False
        return abs((la + lb) if a["market"] == "spread" else (la - lb)) < 1e-9
    return True


def mark_conflicts(comps):
    """Dec 20 replay: the rule fired BOTH sides of two games this week. Flag it in the note instead of hiding it."""
    for c in comps:
        c["conflict"] = any(o is not c and opposite(c["rep"], o["rep"]) for o in comps)
    return comps


def game_key(c):
    """A label only. Venues spell teams differently ('Baltimore' vs 'Baltimore Ravens'), so the SAME game can get two
    keys - never use this to decide 'same game'; use same_fixture() (the monitor's own same_game)."""
    r = c["rep"]
    return f'{r.get("league")}|{r.get("date")}|' + "/".join(sorted(" ".join(sorted(lm.toks(t, LEAGUE))) for t in r.get("teams") or []))


def same_fixture(a, b):
    """Same NFL game by the monitor's own matching (tolerates 'Baltimore' vs 'Baltimore Ravens')."""
    if not a.get("teams") or not b.get("teams") or a.get("date") != b.get("date"):
        return False
    return bool(lm.same_game({"league": LEAGUE, "date": a["date"], "teams": list(a["teams"])},
                             {"league": LEAGUE, "date": b["date"], "teams": list(b["teams"])}))


def rec_fixture(v):
    """{date, teams} of a fired-log row, tolerating rows written before Dec 20 evening (no date; skip rows had no teams)."""
    date = v.get("date")
    if not date and v.get("start_utc"):
        st = ts(v["start_utc"])
        date = datetime.fromtimestamp(st, lm.ET).date().isoformat() if st else None
    teams = v.get("teams") or (list(lm.split_teams(v.get("game") or "") or []) or None)
    return {"date": date, "teams": teams}


def first_per_game(comps):
    """The earliest-completed TWIN on each game (same_fixture), in completion order."""
    out = []
    for c in sorted(comps, key=lambda c: c["at"]["alerted_utc"]):
        if not any(same_fixture(c["rep"], o["rep"]) for o in out):
            out.append(c)
    return out


def kalshi_fee(p):
    import math
    return math.ceil(0.07 * p * (1 - p) * 100 - 1e-9) / 100


def kalshi_spread(a):
    """The signalled team's spread on Kalshi nearest even money: {ticker, taker, line, price, after_fee} or None.
    YES on 'X wins by over S' = X -S at the yes ask; NO on it = the other team +S at the no ask (1 - yes bid)."""
    teams = list(a.get("teams") or [])
    try:
        mine = teams[a["side"]]
    except Exception:
        return None
    me = {"league": LEAGUE, "date": a.get("date"), "teams": teams}
    try:
        evs = lm.k_paged("/events", "events", {"series_ticker": SPREAD_SERIES, "status": "open",
                                                "with_nested_markets": "true", "limit": 200})
    except Exception:
        return None
    best = None
    for ev in evs:
        et = lm.split_teams(ev.get("title", ""))
        d = lm.k_event_date(ev.get("event_ticker", ""))
        if not et or not lm.same_game(me, {"league": LEAGUE, "date": d.isoformat() if d else None, "teams": list(et)}):
            continue
        for mk in ev.get("markets") or []:
            strike = lm.num(mk.get("floor_strike"))
            label = mk.get("yes_sub_title") or mk.get("title") or ""
            if strike is None:
                continue
            t = lm.team_side(label, [mine, teams[1 - a["side"]]], LEAGUE)
            if t == 0:
                taker, line, price = "yes", -strike, lm.k_price(mk, "yes_ask")
            elif t == 1:
                yb = lm.k_price(mk, "yes_bid")
                taker, line, price = "no", strike, (round(1 - yb, 4) if yb is not None else None)
            else:
                continue
            if price is None or not 0.02 < price < 0.98:
                continue
            pf = round(price + kalshi_fee(price), 4)
            cand = {"ticker": mk.get("ticker"), "taker": taker, "line": line, "price": price, "after_fee": pf}
            if best is None or abs(price - 0.5) < abs(best["price"] - 0.5):
                best = cand
    return best


def key_of(c):
    r = c["rep"]
    raw = f'{r.get("league")}|{r.get("date")}|{"/".join(sorted(r.get("teams") or []))}|{r["market"]}|{r.get("side")}|{r.get("line")}'
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def note(c, bet=None):
    a, r = c["at"], c["rep"]
    st = datetime.fromtimestamp(ts(a["start_utc"]), timezone.utc).astimezone(lm.ET).strftime("%a %-I:%M %p ET")
    side = a.get("side_label") or r.get("side_label") or str(r.get("side"))
    books = " · ".join(f"{b.replace('_', ' ').title()} ${v / 1e3:.0f}k" for b, v in
                       sorted(c["books"].items(), key=lambda kv: -kv[1]))
    p = a.get("best_price")
    venue = (a.get("best_price_book") or a.get("book") or "").replace("_", " ").title()
    price = f"{american(p)} {venue} ({100 * p:.1f}% implied, before fee)" if p and 0 < p < 1 else "price not read"
    play = ""
    if a["market"] == "moneyline":
        team = (r.get("teams") or ["?", "?"])[r["side"]] if isinstance(r.get("side"), int) else side
        play = (f"PLAY AS SPREAD: {team} {bet['line']:+g} at {american(bet['after_fee'])} Kalshi "
                f"({100 * bet['after_fee']:.1f}% implied, after fee)\n" if bet else
                f"PLAY AS SPREAD: {team} - no Kalshi spread found, nothing recorded\n")
    n = c.get("ordinal", 1)
    head = ("1st TWIN MONEY alert on this game\n" if n == 1 else
            f"{n}{'nd' if n == 2 else 'rd' if n == 3 else 'th'} TWIN alert on this game - first was "
            f"{(c.get('first_of_game') or {}).get('side')} ({(c.get('first_of_game') or {}).get('market')}); "
            f"NOT in the paper record\n")
    fmt = lambda d: ", ".join(f"{b.replace('_', ' ').title()} ${v / 1e3:.0f}k" for b, v in sorted(d.items(), key=lambda kv: -kv[1]))
    this_side = (f"This side: {c.get('n_alerts', 1)} new-money alert{'s' if c.get('n_alerts', 1) != 1 else ''}"
                 f" (${sum((c.get('side_usd') or {}).values()) / 1e3:.0f}k: {fmt(c.get('side_usd') or {})})\n")
    other = (f"Other side ({c.get('other_label')}): {c['other_n']} alert{'s' if c['other_n'] != 1 else ''}, "
             f"${sum(c['other_usd'].values()) / 1e3:.0f}k ({fmt(c['other_usd'])})\n" if c.get("other_n") else
             "Other side: no new-money alerts\n")
    if n > 1:
        play = ""                     # only the first TWIN per game is a play
    st_s = ts(a["start_utc"])

    def lead(t):
        h = (st_s - ts(t)) / 3600 if t and st_s else None
        if h is None:
            return "?"
        return f"{h / 24:.1f} days" if h >= 36 else f"{h:.1f} h"
    when = (f"First money on this side: "
            f"{datetime.fromtimestamp(ts(c.get('first_utc') or a['alerted_utc']), timezone.utc).astimezone(lm.ET).strftime('%a %-I:%M %p')}"
            f" ({lead(c.get('first_utc') or a['alerted_utc'])} before kickoff); TWIN completed {lead(a['alerted_utc'])} before\n")
    return (f"TWIN MONEY - PAPER ONLY (no bet placed)\n"
            + head + play +
            f"Signal: {side} ({a['market']}) - {a.get('game')}\n"
            f"{st} · {a['market']}\n"
            f"New money: {books}\n"
            + this_side + when + other +
            f"{'Moneyline price' if a['market'] == 'moneyline' else 'Best price now'}: {price}\n"
            + ("WARNING: the OTHER side of this market also has TWIN MONEY - conflicting signal.\n" if c.get("conflict") else "")
            + f"{REPLAY}")


def grade(fired, alerts, now_s):
    """Settle each recorded play: Kalshi spread plays from Kalshi's own market result; spread/total plays from the
    liquidity alert's own graded result (the monitor's grader). Flat 1.00u at the recorded after-fee price."""
    by_key = {(x.get("key"), x.get("alerted_utc")): x for x in alerts}
    n = 0
    for v in fired.values():
        b = v.get("bet")
        if not b or v.get("result") or (ts(v.get("start_utc")) or now_s) > now_s - 3 * 3600:
            continue
        res = None
        if b.get("ticker"):
            try:
                mk = (lm.get(f"{lm.KALSHI}/markets/{b['ticker']}") or {}).get("market") or {}
            except Exception:
                continue
            r = (mk.get("result") or "").lower()
            if r in ("yes", "no"):
                res = "W" if r == b.get("taker") else "L"
        else:
            src = by_key.get((v.get("alert_key"), v.get("alert_utc")))
            if src and src.get("result") in ("W", "L", "P"):
                res = src["result"]
        p = b.get("after_fee")
        if res is None or not p or not 0 < p < 1:
            continue
        v["result"] = res
        v["units"] = round(1 / p - 1, 4) if res == "W" else (-1.0 if res == "L" else 0.0)
        n += 1
    return n


def main(path=None):
    now_s = lm.now_utc().timestamp()
    try:
        with open(path or os.path.join(lm.OUT_DIR, "alerts.json")) as f:
            al = json.load(f)
        al = al if isinstance(al, list) else al.get("alerts") or []
    except Exception as ex:
        print(f"twin money: alerts unreadable ({type(ex).__name__})")
        return 1
    import registry
    fired, why = registry.read_json(FIRED)
    if fired is None and why == "http 404":
        fired = {}
    if not isinstance(fired, dict):
        print(f"twin money: fired log unreadable ({why}) - no alerts this run (never double-send)")
        return 1
    comps = mark_conflicts(completions(candidates(al, now_s)))
    games = {v.get("game_key") for v in fired.values()}
    sent = silent = failed = later = 0
    for c in sorted(comps, key=lambda c: c["at"]["alerted_utc"]):
        k = key_of(c)
        if k in fired:
            continue
        a = c["at"]
        gk = game_key(c)
        earlier = sorted((v for v in fired.values() if v.get("alert_utc") and v["alert_utc"] < a["alerted_utc"] and
                          (v.get("game_key") == gk or same_fixture(rec_fixture(v), c["rep"]))),
                         key=lambda v: v["alert_utc"])
        # Dec 21: the replay's own rule decides "first on the game" - the earliest completion among ALL completions
        # still in the alert window, not only those the log happens to hold (the Dec 20 log was rebuilt mid-day and its
        # older rows had no date, so Cowboys +3.5, Colts/Titans Over and Broncos/Raiders Under were sent as "1st TWIN"
        # although an earlier TWIN existed on each game).
        prior = [o for o in comps if o is not c and o["at"]["alerted_utc"] < a["alerted_utc"] and same_fixture(o["rep"], c["rep"])]
        if prior and not earlier:
            earlier = [{"alert_utc": o["at"]["alerted_utc"], "game": o["at"].get("game")} for o in prior]
        c["ordinal"] = len(earlier) + 1
        c["first_of_game"] = earlier[0] if earlier else None
        fresh = now_s - ts(a["alerted_utc"]) <= FRESH_S
        if earlier:
            # not the first TWIN on this game: alerted (Peter, Dec 20) but NOT in the paper record (first per game only)
            rec = {"game_key": gk, "alert_utc": a["alerted_utc"], "start_utc": a["start_utc"], "game": a.get("game"),
                   "teams": c["rep"].get("teams"), "date": c["rep"].get("date"),
                   "market": a["market"], "side": a.get("side_label"), "ordinal": c["ordinal"], "fresh": fresh,
                   "skipped": "not the first TWIN MONEY alert on this game - alerted, not in the paper record"}
            fired[k] = rec      # Dec 20: Telegram is for the first TWIN per game in the 12-24h band only
            later += 1
            continue
        rec = {"fired_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "alert_utc": a["alerted_utc"],
               "start_utc": a["start_utc"], "game": a.get("game"), "market": a["market"],
               "side": a.get("side_label"), "line": a.get("line"), "books": {b: round(v) for b, v in c["books"].items()},
               "price": a.get("best_price"), "venue": a.get("best_price_book") or a.get("book"), "notified": False,
               "conflict": bool(c.get("conflict")), "game_key": gk, "alert_key": a.get("key"),
               "teams": c["rep"].get("teams"), "date": c["rep"].get("date"), "side_index": a.get("side"),
               "fresh": fresh}
        lead_h = (ts(a["start_utc"]) - ts(c.get("first_utc") or a["alerted_utc"])) / 3600
        rec["first_money_lead_h"] = round(lead_h, 2)
        rec["push_band"] = PUSH_LEAD_H[0] <= lead_h < PUSH_LEAD_H[1]
        bet = None
        if a["market"] == "moneyline":
            bet = kalshi_spread(a) if fresh else None
            rec["bet"] = dict(bet, market="spread") if bet else None
        else:
            rec["bet"] = {"market": a["market"], "line": a.get("line"), "after_fee": a.get("best_price"),
                          "venue": a.get("best_price_book") or a.get("book")}
        if fresh and rec["push_band"]:
            try:
                import executor as ex
                t, n = ex.tg_push("TWIN MONEY 12-24h - PAPER ONLY", note(c, bet))
            except Exception:
                t = n = False
            rec["notified"] = bool(t or n)
            rec["telegram"], rec["ntfy"] = bool(t), bool(n)
            if not (t or n):
                failed += 1
                continue          # not logged: the next run (inside the 30-minute window) tries again
            sent += 1
        else:
            silent += 1
        fired[k] = rec
        games.add(gk)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=120)).strftime("%Y-%m-%d")
    for k in [k for k, v in fired.items() if (v.get("start_utc") or "9")[:10] < cutoff]:
        del fired[k]
    graded = grade(fired, al, now_s)
    ok = registry.put_json(FIRED, fired, message="twin money") if (sent or silent or later or graded) else True
    print(f"twin money: {len(comps)} completed sides in window, {sent} alerts sent, {failed} not delivered, "
          f"{silent} logged without alert (completed >30 min ago), {later} later alerts on an already-fired game, "
          f"{graded} graded; log write {'ok' if ok else 'FAILED'}")
    return 0 if ok and not failed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
