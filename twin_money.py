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
FRESH_S = 30 * 60      # only a side completed in the last 30 minutes alerts (older completions are logged silently)
LOOKBACK_S = 48 * 3600
FIRED = "twin/fired.json"
REPLAY = "Replay (first per game, ML as spread): spreads 32 bets, 22-10, +32.2% ± 15.8 - NOT proven."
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


def candidates(alerts, now_s):
    """NFL pregame alerts of $25k+ new money from the last 48 hours, oldest first."""
    out = []
    for a in alerts:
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
        for a in g["rows"]:
            best[a["book"]] = max(best.get(a["book"], 0.0), a["new_money"])
            vals = sorted(best.values(), reverse=True)
            if len(vals) >= 2 and vals[0] >= MIN_TOP and vals[1] >= MIN_EACH:
                out.append({"rep": g["rep"], "at": a, "books": dict(best)})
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
    r = c["rep"]
    return f'{r.get("league")}|{r.get("date")}|' + "/".join(sorted(" ".join(sorted(lm.toks(t, LEAGUE))) for t in r.get("teams") or []))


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
    return (f"TWIN MONEY - PAPER ONLY (no bet placed)\n"
            + play +
            f"Signal: {side} ({a['market']}) - {a.get('game')}\n"
            f"{st} · {a['market']}\n"
            f"New money: {books}\n"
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
        if gk in games:
            fired[k] = {"game_key": gk, "alert_utc": a["alerted_utc"], "start_utc": a["start_utc"], "skipped":
                        "not the first TWIN MONEY alert on this game (Dec 20 rule: first per game only)"}
            later += 1
            continue
        fresh = now_s - ts(a["alerted_utc"]) <= FRESH_S
        rec = {"fired_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "alert_utc": a["alerted_utc"],
               "start_utc": a["start_utc"], "game": a.get("game"), "market": a["market"],
               "side": a.get("side_label"), "line": a.get("line"), "books": {b: round(v) for b, v in c["books"].items()},
               "price": a.get("best_price"), "venue": a.get("best_price_book") or a.get("book"), "notified": False,
               "conflict": bool(c.get("conflict")), "game_key": gk, "alert_key": a.get("key"),
               "teams": a.get("teams"), "side_index": a.get("side"),
               "fresh": fresh}
        bet = None
        if a["market"] == "moneyline":
            bet = kalshi_spread(a) if fresh else None
            rec["bet"] = dict(bet, market="spread") if bet else None
        else:
            rec["bet"] = {"market": a["market"], "line": a.get("line"), "after_fee": a.get("best_price"),
                          "venue": a.get("best_price_book") or a.get("book")}
        if fresh:
            try:
                import executor as ex
                t, n = ex.tg_push("TWIN MONEY - PAPER ONLY", note(c, bet))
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
