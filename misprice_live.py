#!/usr/bin/env python3
"""MISPRICE BOT - REAL MONEY (Dec 24, 2026). Peter: "make mispri[c]e bot take offer and what ever is not filled will rest on
novig; if the line is not there we add or - the hook in our favor and adjust the price to alert conver[s]ion"; "if hr to tell me
to play it manual"; "size is to win 200 if - and risk 200 if +"; "make sure it places [a] bid if the line is not there";
"10 max plays"; "ok turn it on make sure it works right"; "i want to make sure this is the only thing on".

SHIPS OFF. An order goes out only when ALL are on: EXEC_LIVE, EXEC_MISPRICE_LIVE, EXEC_NOVIG_SUBMIT, EXEC_UNIT_LEDGER (repo
variables; Peter flips them) AND LIVE_ONLY_LANE names misprice. The rules are the paper bot's (misprice_paper.py): same signal,
same hook lines and prices, same size. What is different with real money:
  venue     Novig only, sent through book_live.novig_place: STOP switch, daily stop, $415 order cap and home PC, unchanged
  price     snapped to Novig's half-point grid, never worse than the alert price; nothing past -130
  bids      Dec 26 (Peter: "make it rest until 30 minutes before game starts or pin moves"): ONE bid rests until 30 minutes
            before the start. Every pass re-reads Pinnacle; when the edge at our price is under 2% the bid is CANCELLED on
            Novig (book_live.novig_cancel -> the home PC, one order by id) and goes back up only if the edge returns.
            It is also cancelled when the bot is switched off or pauses itself: off means nothing of ours is resting.
            (Before Dec 26 the home PC had no cancel, so a bid lived 10 minutes and "pulled" meant "not re-posted".)
  ProphetX  Dec 26 (Peter: "It could take offer prophetx what doesn't fill goes to novig"). SHIPS OFF behind its own repo
            variable EXEC_MISPRICE_PX. Once per signal, before any Novig bid: take what ProphetX offers at the ALERT line at the
            alert's after-fee price or better (never past -130 after the fee, never under a 2% edge when Pinnacle is readable),
            fill-or-kill through px_live.place - its STOP switch, daily stop and $415 cap unchanged. What it fills counts
            against the same one unit; the balance goes to Novig exactly as before.
  one game  one bet per game; a game Peter already holds on Novig or logged by hand is left alone, before and during
  size      Dec 27 (Peter: "Change all bot plays to risk 250."): every play RISKS $250 at any price (was: to win 200 / risk 200)
  limits    10 plays a day, $2,600 a day, off after -$2,500 of graded losses (Dec 27, Peter: "Yes move it to 2500"; was -$1,000) until EXEC_MISPRICE_RESUME=<date> is set
  unknown   an order whose fate cannot be read freezes that game and tells Peter - never sent again
  no doubles  the play is written to the private store BEFORE it is sent; if that write fails nothing is sent
Every signal ends in one Telegram: BOT HAS IT, or BOT DID NOT BET with the reason. Public log: counts only."""
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import best_line
import book_check as bc
import book_live
import exec_evidence as ee
import executor as ex
import liquidity_monitor as lm
import misprice_paper as mp
import novig_reconcile as nvr
import px_live
import registry
import sharp_monitor as sm

LANE, TAG = "misprice", "[MISPRICE]"
OUT, COPY = "registry/misprice_live.json", "muse_transfers/misprice_live.json"
UNIT, MAX_PLAYS, DAILY_RISK, LOSS_PAUSE = ex.MISPRICE_UNIT, ex.MISPRICE_MAX_PLAYS, ex.MISPRICE_DAILY_RISK, -2500.0
LOSS_SLACK = 25.0     # a full $250 play fills at $249-and-change (whole contracts), so ten straight losses read about -$2,499: that IS the -$2,500
CAP_P, GRID, MIN_EDGE, STOP_MIN = 0.565, 0.005, 0.02, 30     # -130 = 56.52%: the highest grid price not worse than it
RAISE, LOW_P = 0.01, 0.05     # a low bid moves up when a full point more keeps the 2%; no bid under 5%
BID_MS, HOOK_MS, MIN_MS = 600000, 300000, 300000      # BID_MS only marks the resting order in plan(); work() sets its real life
REST_MAX_MS, BLIND_PASSES, PULL_TELL = 86400000, 2, 4        # the home PC refuses a ttl over 24h; passes without Pinnacle before pulling; unconfirmed pulls before CHECK NOVIG
MIN_USD, MIN_HOOK_USD = 5.0, 10.0
RUN_BUDGET_S, WAIT_ROW_S = 720, 110
T0 = time.time()
def risk_full(p):
    """Dollars risked for one whole play. Dec 27 (Peter: "Change all bot plays to risk 250."): a flat $250 at ANY price - no
    longer "to win 200 at minus money". The paper lane (misprice_paper.risk_full) keeps its own $200 rule and history."""
    return UNIT


PX_ON = (os.environ.get("EXEC_MISPRICE_PX") or "off").strip().lower() == "on"     # ProphetX take: repo variable, Peter flips it
PX_CAP_AM = -130
PX_TRADE_FEE = sm.PX_TAKER      # ProphetX since Dec 10: 0.025 x payout x p x (1-p) on every trade, win or lose (= clv_basis.PX_PER_TRADE_COEF;
                          # Peter's own Dec 26 ticket: $236 at 54.75% paid a $2.67 fee). Net price = p x (1 + 0.025 x (1 - p)).
px_net = lambda p: p * (1 + PX_TRADE_FEE * (1 - p))
HOLD = {"on": False}      # an order is not on the home PC's record yet: another dispatch could push it out of GitHub's one-job queue
KEEP = ("src", "hr_bet", "alert_utc", "game", "bet", "sport", "start_utc", "kind", "book_key", "price", "price_after_fee", "edge_pct")
OPEN = ("waiting", "bidding")


def src(a):
    return "BM1" if a.get("src") == "BM1" else "MISPRICE"


def tag(a):
    return f"[{src(a)}]"


# Dec 30 (Peter: "Let's fix it and move it to bot"): BM1's NFL totals are a second SIGNAL for this bot, not a second bot - same
# switches, order path, one-game rule, 10 plays / $2,600 a day and loss pause ("Share them"). Different for BM1 only:
#   price  the exchange's own number and price at the alert, whatever the edge (Peter: "Exchange price at the alert")
#   size   $200 a play (Dec 30, Peter: "Make it 200"; was $100): BM1_RISK / UNIT of the unit. It does not grow by itself.
#   pulls  the resting bid is pulled when Pinnacle has moved a full point against us since the first look, not at a 2% edge
BM1_RISK, BM1_SLIP = 200.0, 0.01
BM1_ON = (os.environ.get("EXEC_BM1_BOT") or "off").strip().lower() == "on"


def full(play):
    """The whole bet, as a share of the $250 unit every size below is counted in."""
    return BM1_RISK / UNIT if src(play["a"]) == "BM1" else 1.0


def min_edge(play):
    """The Pinnacle edge under which nothing is bid or left up. BM1: one point under its first reading (None = not read yet)."""
    if src(play["a"]) != "BM1":
        return MIN_EDGE
    return play["edge0"] - BM1_SLIP if play.get("edge0") is not None else -9.0


def on(name):
    return (os.environ.get(name) or "").strip().lower() == "on"


def why_off():
    """None when real orders may go out; else the first reason they may not."""
    if ex.only_lane() != LANE:
        return "the lock file does not name misprice"
    for v in ("EXEC_LIVE", "EXEC_MISPRICE_LIVE", "EXEC_NOVIG_SUBMIT", "EXEC_UNIT_LEDGER"):
        if not on(v):
            return f"{v} is not on"
    return None


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def et_day(t):
    return t.astimezone(lm.ET).date().isoformat()


tg = ee.telegram_only      # this lane's own messages; TELEGRAM_OFF still silences every other sender


# ------------------------------------------------------------------------------------------------- price and size
def snap(p):
    return round(int(p / GRID + 1e-6) * GRID, 3)


def alert_limit(a, p):
    """The alert price on Novig's grid. A NOVIG alert's own price is on the grid already (52.5% shows as -111): that same price
    is used. Any other venue's price goes DOWN to the grid. Never a worse price than the alert."""
    if a.get("book_key") == "novig":
        g = round(round(p / GRID) * GRID, 3)
        if 1 / g >= 1 / p - ee.PRICE_TOL:
            return g
    return snap(p)


def worth(play, line, p, screen):
    """Dec 31 (Peter: "Ok fix it. Make sure a bid gets placed"): the highest grid price, never above `p`, that leaves a MISPRICE bid
    its 2% at Pinnacle's price now. Before this only `p` itself was tried, so a 1.6% edge there meant no bid at all. BM1 keeps its
    own rule, and an unreadable Pinnacle changes nothing here (the callers decide)."""
    a = play["a"]
    e = mp.pin_edge(a, play["mt"], play["sd"], line, p, screen) if src(a) != "BM1" else None
    return p if e is None or e >= MIN_EDGE else snap((1 + e) * p / (1 + MIN_EDGE))


def take_cap(a, p):
    """Dec 28: the worst Novig price the bot may TAKE where it may BID `p`. A take pays Novig's fee and a resting bid does not.
    A Novig alert's `p` is the price Novig showed, and its after-fee cost is the alert's own after-fee price, so it is taken as
    shown; any other venue's `p` is an after-fee price, so the offer must be cheaper by the fee. Never past -130 after the fee."""
    return min(p if a.get("book_key") == "novig" else snap(sm.novig_gross(p)), snap(sm.novig_gross(mp.prob(PX_CAP_AM))))


def limits(a):
    """(market, side, [(line, limit, name)]) - the paper bot's lines at prices Novig accepts. These are BID prices (no fee);
    take_cap() is the lower price for taking. A Novig alert is read at the price it showed."""
    mt, sd, opts = mp.options(dict(a, price_after_fee=a["price"]) if a.get("book_key") == "novig" and a.get("price") is not None else a)
    return mt, sd, [(ln, alert_limit(a, p) if i == 0 else min(snap(p), CAP_P), nm) for i, (ln, p, nm) in enumerate(opts)]


def count_for(share, p):
    """Whole $1 payouts for this share of the unit at price p, rounded DOWN."""
    return int(share * risk_full(p) / p + 1e-9)


def share_of(count, p):
    return count * p / risk_full(p)


def look(a, line, novig):
    """Novig's market at exactly this line: offers to us, best first, and the ids. None = not listed / unreadable."""
    try:
        r = bc.check_alert(dict(a, bet=mp.text_at(a, line)), *novig)
    except Exception:
        return None
    if r.get("status") != "ok" or not r.get("exact_line") or not r.get("outcome_id"):
        return None
    return {"offers": sorted((float(x["price"]), float(x["dollars"])) for x in r.get("buy_levels") or []),
            "oid": r["outcome_id"], "mid": r.get("market_id")}


def offered(m, limit, want):
    """Share of the unit offered at the limit or better, up to `want`."""
    s = 0.0
    for p, d in m["offers"]:
        if p > limit + 1e-6 or s >= want:
            break
        s += d / risk_full(p)
    return min(s, want)


def plan(lims, seen, left, a=None):
    """Orders for one round, sizes adding to `left` or less: hook offers first (what the first listed line cannot fill now), then
    ONE order on the first listed line for all the rest - it takes every offer inside take_cap and rests the balance. An offer
    too dear once Novig's fee is added is not taken: the bid then sits one step under it, where it rests free."""
    a = a or {"book_key": "novig"}
    listed = [(ln, p, nm, seen[ln]) for ln, p, nm in lims if seen.get(ln)]
    if not listed:
        return []
    out, (hl, hp, hn, hm) = [], listed[0]
    cap = take_cap(a, hp)
    need = left - offered(hm, cap, left)
    for ln, p, nm, m in listed[1:]:
        p = take_cap(a, p)
        c = count_for(offered(m, p, need), p) if need > 1e-6 else 0
        if c * p >= MIN_HOOK_USD:
            out.append({"line": ln, "p": p, "hook": nm, "count": c, "oid": m["oid"], "ms": HOOK_MS, "takes": True})
            need -= share_of(c, p)
            left -= share_of(c, p)
    best = hm["offers"][0][0] if hm["offers"] else 9
    takes = best <= cap + 1e-6
    if takes:
        hp = min(hp, cap)
    elif best <= hp + 1e-6:
        hp = round(best - GRID, 3)
    c = count_for(left, hp)
    if c * hp >= MIN_USD:
        out.append({"line": hl, "p": hp, "hook": hn, "count": c, "oid": hm["oid"], "ms": BID_MS, "takes": takes})
    return out


def px_ids(store):
    return [str(o["px_id"]) for p in store["plays"].values() for o in p["orders"] if o.get("px_id")]


def px_take(store, play, share, screen, now):
    """ONE fill-or-kill on ProphetX for up to `share` of the unit. The order is written down before it is sent, the fill is
    READ from ProphetX's trades, and an order whose fate is unclear freezes the game - the same rules as a Novig order."""
    a, (line, _, _) = play["a"], play["lims"][0]
    note = lambda s: play.__setitem__("events", ((play.get("events") or []) + [[iso(now), "prophetx: " + s]])[-60:])
    thr = a.get("price_after_fee") if a.get("price_after_fee") is not None else a.get("price")
    teams = lm.split_teams(a.get("game") or "")
    if thr is None or not teams:
        return note("alert has no price")
    thr = max(int(thr), PX_CAP_AM)
    try:
        r = bc.px_check(a, play["mt"], play["sd"], line, thr, teams)
    except Exception as e:
        return note(f"unreadable ({type(e).__name__})")
    if r.get("status") != "ok" or (line is not None and not r.get("exact_line")):
        return note(str(r.get("status")) if r.get("status") != "ok" else "alert line not listed")
    buy = [x for x in r.get("buy_levels") or [] if x.get("strike_id") and x.get("american_after_fee") is not None and x["american_after_fee"] >= thr]
    if not buy:
        return note("nothing offered at the alert price")
    e = mp.pin_edge(a, play["mt"], play["sd"], line, px_net(mp.prob(buy[0]["american"])), screen)
    if e is not None and e < min_edge(play):
        return note(f"edge {100 * e:+.1f}%")
    strike, limit, stake = ex.px_limit({"thr": thr, "buy": buy}, round(share * risk_full(mp.prob(buy[0]["american_after_fee"])), 2))
    if not strike or limit is None:
        return note("nothing to take")
    pd = mp.prob(int(limit))
    pl = px_net(pd)                                              # the worst price this order can fill at, after the fee
    pd = mp.prob(int(limit))                                     # the price ProphetX shows: the one-unit guard and the size use this one
    stake = round(min(stake, share * risk_full(pd)), 2)       # never more than the share at THAT price
    if stake < MIN_HOOK_USD:
        return note("under $10 offered")
    o = {"venue": "prophetx", "line": line, "p": round(pd, 5), "p_net": round(pl, 5), "hook": "alert line", "count": stake / pd, "oid": strike, "ms": 0, "limit_am": int(limit),
         "intent": uuid.uuid4().hex[:16], "utc": iso(now), "ends": iso(now), "state": "sending", "filled_qty": 0, "filled_usd": 0.0}
    rr = {"play": {"source": LANE, "sport": a["sport"], "game": a["game"], "bet": a["bet"], "start_utc": a["start_utc"]},
          "live": {"lane": LANE, "book": "prophetx", "risk": stake, "line": line, "shown": int(limit), "unit": UNIT, "client_id": o["intent"]}}
    if ex.only_lane_why(rr) or ex.derive_key(rr["play"]) != play["key"]:
        return note("locked")
    try:
        grant = ex._unit_ledger_guard(rr, f"{LANE}-{o['intent']}", "prophetx", stake=stake, shown=int(limit), unit=UNIT)
        got = ex._unit_ledger_consume(grant, stake)
        if grant is None or got is None or float(got) < stake - 0.01:
            raise RuntimeError("the unit was not reserved in full")
    except Exception as e:
        return note(f"one-unit guard refused it ({type(e).__name__}: {str(e)[:140]})")
    play["orders"].append(o)
    if not save(store):
        play["orders"].remove(o)
        void(o, play, "store write failed before sending")
        raise Stop("the bot's record could not be saved")
    px_live.set_bot_orders(px_ids(store))
    res = px_live.place(strike, int(limit), stake, f"{a['sport']} {a['game']} | {tag(a)} {bet_at(a, line)} {int(limit):+d}")
    if res.get("status") == "refused":                            # refused before anything was sent
        play["orders"].remove(o)
        void(o, play, res.get("reason"))
        save(store)
        return note("refused: " + str(res.get("reason"))[:120])
    o["px_id"] = res.get("order_id")
    f = res.get("filled_stake")
    if res.get("status") != "placed" or not res.get("fills_read") or f is None:
        o["state"] = "unknown"                                    # it may exist: never sent again, the whole stake stays held
        play["state"], play["why"] = "frozen", "a ProphetX order may or may not have filled"
        save(store)
        return
    f = round(float(f), 2)
    o.update(state="sent", ended=True, filled_usd=f, filled_qty=int(round(f * 100 / pd)), avg_am=res.get("avg_price"))
    if not save(store):
        raise Stop("the ProphetX order went out but its record could not be updated")
    # fill-or-kill: what did not match is gone, so the one-unit hold drops to the fill (executor's own settle, the one live_remainder uses)
    if grant is not None and not ex._remainder_settle_first({"_ledger_grant": grant, "book": "prophetx"}, {"fills_read": True, "filled_stake": f, "order_id": o["px_id"], "asked_stake": stake}):
        print("misprice bot: ProphetX leg not settled in the one-unit guard - it keeps its full hold")
        o["unsettled"] = True
    try:
        registry.put_rows([{"key": f"{LANE}|{play['key']}", "source": LANE, "signal": src(a), "journal": True, "decided_utc": o["utc"], "start_utc": a["start_utc"],
                            "alert_price_after_fee": a.get("price_after_fee"),
                            "latency_s": round((ee.ts(o["utc"]) - ee.ts(a["alert_utc"])).total_seconds()),
                            "live_order": {"status": "placed", "order_id": o["px_id"], "book": "prophetx", "asked_stake": stake, "filled_stake": f,
                                           "avg_price": res.get("avg_price"), "limit": int(limit), "resting": False, "submitted_utc": o["utc"],
                                           "client_id": o["intent"], "intent": False, **ex.fee_meta("prophetx")}}])
    except Exception as e:
        print(f"misprice bot: ProphetX order row not stored ({type(e).__name__})")
    note(f"filled {100 * f / stake:.0f}% of the order")
    if f > 0:
        left = max(0.0, 1 - used(play) / full(play))
        tg(f"{tag(a)} FILLED ${f:,.0f} to win ${f * (1 / pl - 1):,.0f} at {pct(pl)} after fee\n{bet_at(a, line)} on PROPHETX\n{when(a)}\n"
           + (f"{100 * left:.0f}% of the bet is still open - that goes to Novig as a bid." if left > .03 else "That is the full bet."))


# ------------------------------------------------------------------------------------------------- the play's own numbers
def used(play):
    """Share of the unit spoken for: fills, plus the whole of any order not proven ended."""
    s = 0.0
    for o in play["orders"]:
        full = share_of(o["count"], o["p"])
        s += full * (o["filled_qty"] / (o["count"] * 100.0)) if o.get("ended") else full
    return s


def filled_usd(play):
    return sum(o.get("filled_usd") or 0 for o in play["orders"])


def at_risk(play):
    return sum((o.get("filled_usd") or 0) if o.get("ended") else o["count"] * o["p"] for o in play["orders"])


def bet_at(a, line):
    return mp.text_at(a, line).split(" (")[0]


def when(a):
    return f"{a['game']} ({a['sport']}) - {ee.ts(a['start_utc']).astimezone(lm.ET):%a %-I:%M %p ET}"


def pct(p):
    return f"{100 * p:.1f}% ({mp.am(p):+d})"


# ------------------------------------------------------------------------------------------------- reads
def fresh_screen(now):
    try:
        s = json.load(open("odds_screen.json"))
        return s if now - ee.ts(s["updated_utc"]) <= timedelta(minutes=20) else None
    except Exception:
        return None


def catalog(now, last):
    evs, mks = bc.novig_catalog(int(now.timestamp() * 1000), int(last.timestamp() * 1000) + 6 * 3600 * 1000)
    m = {}
    for x in mks:
        m.setdefault(x.get("eventId"), []).append(x)
    ee.name_novig_sides(evs, m)
    return {e["eventId"]: e for e in evs}, m


def same_game(g, a):
    """Is the game text `g` this alert's game? Both teams must be named (either order)."""
    t, mine = lm.split_teams(str(g or "")), lm.split_teams(a["game"])
    if not t or not mine:
        return False
    s = {lm.team_side(x, list(mine), a["sport"]) for x in t}
    return s == {0, 1}


def held(a, mids, positions, notes, ours=0):
    """Why this game is left alone, or None. Novig positions beyond the bot's own contracts, or a bet Peter logged."""
    if positions is None:
        return "your Novig positions could not be read"
    if notes is None:
        return "your hand-logged bets could not be read"
    q = sum(int(x.get("qty") or 0) for x in positions if x.get("marketId") in mids or same_game(x.get("game"), a))
    if q > ours + 1:
        return "you already have a Novig bet on this game"
    import manual_over               # Dec 30 (Peter): a game that is over never blocks a new play
    if any(same_game(n.get("game"), a) and n.get("source") != LANE and not manual_over.over(n) for n in notes if isinstance(n, dict)):
        return "you already logged a bet on this game"
    return None


# ------------------------------------------------------------------------------------------------- sending
class Stop(Exception):
    """Nothing more may be sent this run."""


def save(store):
    store["updated_utc"] = iso(datetime.now(timezone.utc))
    return registry.put_json(OUT, store, message="misprice bot")


def runner_row(cid):
    d, _ = registry.read_json("snapshot/novig_orders.json")
    return next((o for o in (d or {}).get("orders") or [] if str(o.get("client_id")) == str(cid)), None)


def wait_row(cid, secs=None):
    """The home PC runs one job at a time and GitHub keeps only ONE waiting, so the next order must not be sent until this one
    is on the PC's record. That record is written before the order reaches Novig."""
    end = time.time() + (WAIT_ROW_S if secs is None else secs)
    while True:
        r = runner_row(cid)
        if r and str(r.get("status")).upper() != "SENDING":
            return r
        if time.time() >= end:
            return r
        time.sleep(8)


def order_row(play, o):
    a = play["a"]
    return {"key": f"{LANE}|{play['key']}", "source": LANE, "signal": src(a), "journal": True, "decided_utc": o["utc"], "start_utc": a["start_utc"],
            "alert_price_after_fee": a.get("price_after_fee"),
            "latency_s": round((ee.ts(o["utc"]) - ee.ts(a["alert_utc"])).total_seconds()),
            "live_rest": {"status": "placed", "order_id": o["cid"], "book": "novig", "asked_stake": round(o["count"] * o["p"], 2),
                          "filled_stake": None, "avg_price": None, "limit": mp.am(o["p"]), "resting": True, "expires_utc": o["ends"],
                          "submitted_utc": o["utc"], "client_id": o["intent"], "intent": False, **ex.fee_meta("novig", maker=not o.get("takes"))}}


def send_order(store, play, o, now):
    """One order: reserve the unit, write it down, send it, wait for the home PC. Returns None, or why it was not sent."""
    a = play["a"]
    stake = round(o["count"] * o["p"], 2)
    exact = round(-100 * o["p"] / (1 - o["p"]) if o["p"] >= .5 else 100 * (1 - o["p"]) / o["p"], 6)
    o.update(intent=uuid.uuid4().hex[:16], utc=iso(now), state="sending", ends=iso(now + timedelta(milliseconds=o["ms"])))
    r = {"play": {"source": LANE, "sport": a["sport"], "game": a["game"], "bet": a["bet"], "start_utc": a["start_utc"]},
         "live": {"lane": LANE, "book": "novig", "risk": stake, "line": o["line"], "shown": exact, "unit": UNIT, "client_id": o["intent"]}}
    if ex.only_lane_why(r):
        return "locked"
    if ex.derive_key(r["play"]) != play["key"]:
        return "the bet could not be identified"
    try:
        grant = ex._unit_ledger_guard(r, f"{LANE}-{o['intent']}", "novig", stake=stake, shown=exact, unit=UNIT)
        got = ex._unit_ledger_consume(grant, stake)
        if grant is None or got is None or float(got) < stake - 0.01:
            raise RuntimeError("the unit was not reserved in full")
    except Exception as e:
        return f"the one-unit guard refused it ({type(e).__name__}: {str(e)[:90]})"
    play["orders"].append(o)
    if not save(store):                      # the write-ahead: no record, no order
        play["orders"].remove(o)
        void(o, play, "store write failed before sending")
        raise Stop("the bot's record could not be saved")
    label = f"{a['sport']} {a['game']} | {tag(a)} {bet_at(a, o['line'])} {mp.am(o['p']):+d}"
    res = book_live.novig_place(o["oid"], o["p"], o["count"] * 100, label, o["ms"], play["key"])
    if res.get("status") == "refused":       # refused before anything left this machine
        play["orders"].remove(o)
        void(o, play, res.get("reason"))
        save(store)
        return str(res.get("reason"))[:200]
    if res.get("status") != "placed":
        o["state"] = "unknown"
        save(store)
        return None                          # work() freezes the game and tells Peter
    o.update(state="sent", cid=res["client_id"])
    if not save(store):
        raise Stop("the order went out but its record could not be updated")
    try:
        if not registry.put_rows([order_row(play, o)]):
            print("misprice bot: order row not stored")
    except Exception as e:
        print(f"misprice bot: order row not stored ({type(e).__name__})")
    row = wait_row(o["cid"])
    st = str((row or {}).get("status") or "").upper()
    if st == "REFUSED":                      # the home PC's own limits or guard: it never reached Novig
        play["orders"].remove(o)
        void(o, play, "home PC refused it before Novig")
        save(store)
        return f"your home PC refused it ({str(row.get('error') or 'no reason given')[:120]})"
    o["confirmed"] = st in ("OPEN", "FILLED", "CANCELED", "PENDING")
    if st == "UNKNOWN":
        o["state"] = "unknown"
        save(store)
    return None


def void(o, play, why):
    """The order never left: say so in the shared records so the unit is free again. Best effort - a miss keeps it held."""
    try:
        registry.put_rows([{"client_id": o["intent"], "voided": True, "decided_utc": o["utc"], "key": f"{LANE}|{play['key']}", "source": LANE,
                            "live_order": {"status": "void", "order_id": "intent-" + o["intent"], "book": "novig", "client_id": o["intent"],
                                           "intent": True, "voided": True, "void_why": str(why)[:200], "asked_stake": 0.0, "filled_stake": 0.0}}])
        ex._unit_ledger_release(o["intent"], str(why)[:120])
    except Exception as e:
        print(f"misprice bot: void not recorded ({type(e).__name__})")


# ------------------------------------------------------------------------------------------------- following orders
def sync(play, venue, now):
    """Bring every order up to what the home PC read from Novig. Fills are told once, first line first."""
    by, fb = venue
    a, news = play["a"], []
    for o in play["orders"]:
        if o.get("ended") or o.get("venue") == "prophetx":
            continue
        # Dec 26: a bid now rests for hours, so "25 minutes past its end" would leave an order the home PC NEVER confirmed
        # unfrozen all afternoon. One with no row on the home PC's record keeps the old clock (10 minutes + 25).
        unseen = (o.get("cid") not in by) if by is not None else not o.get("confirmed")
        late = now > (min(ee.ts(o["ends"]), ee.ts(o["utc"]) + timedelta(milliseconds=BID_MS)) if unseen else ee.ts(o["ends"])) + timedelta(minutes=25)
        if o["state"] in ("sending", "unknown"):      # a run died mid-send, or GitHub's answer was unclear
            play["state"], play["why"] = "frozen", "an order may or may not have reached Novig"
        elif by is None:
            if late:
                play["state"], play["why"] = "frozen", "your home PC's order results cannot be read"
            continue
        else:
            leg = {"order_id": o["cid"], "resting": True}
            cls, ev = nvr.classify(leg, by, fb)
            st = str(ev.get("venue_status") or "").upper()
            if ev.get("fill_read") is True or ev.get("filled_qty"):
                q = int(ev.get("filled_qty") or 0)
                row = by.get(o["cid"]) or {}
                cost = row.get("filled_cost") if row.get("filled_cost") is not None else q * o["p"] / 100
                if q > (o.get("filled_qty") or 0):
                    new = q - (o.get("filled_qty") or 0)
                    add = float(cost) - (o.get("filled_usd") or 0)
                    news.append((o, new, add))
                o["filled_qty"], o["filled_usd"] = q, round(float(cost), 2)
            done = (cls in (nvr.FILLED, nvr.TERMINAL) or (cls == nvr.PARTIAL and st in nvr.RELEASABLE))
            if done:
                o.setdefault("filled_qty", 0)
                if st == "REFUSED":
                    o["refused"] = str((by.get(o["cid"]) or {}).get("error") or "")[:160]
                    void(o, play, "home PC refused it before Novig")
                    o["ended"] = True
                elif ex.bm1_ledger_settle(leg, cls, ev, by):
                    o["ended"] = True
                elif late:
                    play["state"], play["why"] = "frozen", "the finished order could not be cleared in the one-unit guard"
            elif late:
                play["state"], play["why"] = "frozen", "Novig never confirmed how an order ended"
    if news:
        q, usd = sum(n for _, n, _ in news), sum(u for _, _, u in news)
        p = usd * 100 / q if q else 0
        left = max(0.0, 1 - sum(share_of(o["count"], o["p"]) * (o.get("filled_qty") or 0) / (o["count"] * 100.0) for o in play["orders"]) / full(play))
        fee = " before Novig's take fee" if any(o.get("takes") for o, _, _ in news) else ""
        lines = " / ".join(dict.fromkeys(bet_at(a, o["line"]) for o, _, _ in news))
        tg(f"{tag(a)} FILLED ${usd:,.0f} to win ${q / 100 - usd:,.0f} at {pct(p)}{fee}\n{lines} on Novig\n{when(a)}\n"
           + (f"In so far: ${filled_usd(play):,.0f}. {100 * left:.0f}% of the bet is still open." if left > .03 else "That is the full bet."))
    tell_frozen(play)


def tell_frozen(play):
    a = play["a"]
    if play["state"] == "frozen" and not play.get("told_frozen"):
        play["told_frozen"] = True
        tg(f"{tag(a)} CHECK {'PROPHETX' if 'ProphetX' in str(play.get('why')) else 'NOVIG'} - {play['why']}\n{bet_at(a, play['orders'][-1]['line'])}\n{when(a)}\nThe bot will not send anything else on this game.")


def pull(play, by, screen, now, force=None):
    """Cancel this game's resting bid when Pinnacle's edge at OUR price is gone - or, with `force`, whatever Pinnacle says
    (switched off / paused). Asked again every pass until the home PC's row reads the order ended; sync() then ends it and
    work() re-bids only on a 2%+ edge. Never touches an order whose fate is unknown, and never a filled quantity."""
    a = play["a"]
    live = [o for o in play["orders"] if not o.get("ended") and o.get("state") == "sent" and o.get("cid")]
    if not live or play["state"] == "frozen":
        return
    for o in live:
        why = force
        if not why:
            e = mp.pin_edge(a, play["mt"], play["sd"], o["line"], o["p"], screen)
            if e is None:
                o["blind"] = o.get("blind", 0) + 1
                why = "Pinnacle could not be read" if o["blind"] >= BLIND_PASSES else None
            else:
                o["blind"] = 0
                why = f"edge {100 * e:+.1f}%" if e < min_edge(play) else None
                if not why and o.get("top") and worth(play, o["line"], o["top"], screen) >= o["p"] + RAISE - 1e-9:
                    why = "raise"                       # a bid that went up low: Pinnacle is back, so it may pay more again
        if not why:
            if o.get("pulls") and not force:
                o["pulls"] = 0                          # the edge came back before the cancel landed: leave the bid up
            continue
        row = (by or {}).get(o["cid"]) or {}
        if str(row.get("status") or "").upper() in ("FILLED", "CANCELED", "CANCELLED", "REJECTED", "REFUSED"):
            continue                                    # already over; sync() ends it
        if not row.get("order_id"):
            play["events"] = (play.get("events") or []) + [[iso(now), "pull waiting: Novig's order id not read yet"]]
            continue
        res = book_live.novig_cancel(o["cid"], row["order_id"])
        o["pulls"], o["pull_utc"] = o.get("pulls", 0) + 1, o.get("pull_utc") or iso(now)
        play["events"] = ((play.get("events") or []) + [[iso(now), f"pull ({why}): {res.get('status')}"]])[-60:]
        if o["pulls"] == 1 and not force and why != "raise" and not play.get("told_pull"):
            play["told_pull"] = True
            tg(f"{tag(a)} BOT PULLED THE BID - {('Pinnacle moved against it' if src(a) == 'BM1' else 'Pinnacle moved') if why.startswith('edge') else why}\n{bet_at(a, o['line'])}\n{when(a)}\n"
               + ("It bids again if the edge comes back. You do nothing." if src(a) == "BM1" else "It goes back up at a lower price that still has the 2% edge. You do nothing."))
        if o["pulls"] == PULL_TELL and not o.get("told_stuck"):
            o["told_stuck"] = True
            tg(f"{tag(a)} CHECK NOVIG - the bot asked {PULL_TELL} times and the bid is still up\n{bet_at(a, o['line'])} at {pct(o['p'])}\n{when(a)}\n"
               f"Cancel it in the Novig app ({why}). The bot keeps asking.")


def close(play, state, why, msg=True):
    play["state"], play["why"] = state, why
    a, f = play["a"], filled_usd(play)
    if msg:
        tg(f"{tag(a)} DONE - " + (f"${f:,.0f} filled, the rest did not" if f else "NOT FILLED") + f"\n{a['bet'].split(' (')[0]}\n{when(a)}\n{why}")


def work(store, play, novig, screen, positions, notes, now, venue_ok=True):
    """The next round for one game: nothing while an order is still working (pull() watches that one); bid only on Pinnacle's current edge."""
    a = play["a"]
    left_ms = (ee.ts(a["start_utc"]) - timedelta(minutes=STOP_MIN) - now).total_seconds() * 1000
    if any(not o.get("ended") for o in play["orders"]):
        return
    left = full(play) - used(play)
    first = not play["orders"]
    if left * risk_full(play["lims"][0][1]) < MIN_USD:
        play["state"], play["why"] = "filled", "full bet"
        return
    if left_ms < MIN_MS:
        return close(play, "ended", "The last bid ended 30 minutes before the start." if play["orders"] else
                     "No bid went up: Pinnacle could not be read." if "Pinnacle not readable" in str((play.get("events") or [""])[-1]) else
                     "No bid went up: the edge was gone." if "no bid" in str((play.get("events") or [""])[-1]) else "Novig never listed this line.")
    refused = [o for o in play["orders"] if o.get("refused")]
    if len(refused) >= 3:
        return close(play, "ended", f"Your home PC refused three orders ({refused[-1]['refused'][:80]}). PLAY MANUAL if you still want it.")
    if HOLD["on"]:
        return refuse(store, play, "your home PC is not answering") if first else None
    if novig is None or time.time() - T0 > RUN_BUDGET_S:
        return
    if src(a) == "BM1" and play.get("edge0") is None:
        play["edge0"] = mp.pin_edge(a, play["mt"], play["sd"], play["lims"][0][0], play["lims"][0][1], screen)
    if PX_ON and first and not play.get("px_tried"):
        h = held(a, set(play.get("mids") or []), positions, notes, 0)
        if h:
            return refuse(store, play, h)
        play["px_tried"] = True
        px_take(store, play, left, screen, now)
        if play["state"] == "frozen":
            return tell_frozen(play)
        left, first = full(play) - used(play), not play["orders"]
        if left * risk_full(play["lims"][0][1]) < MIN_USD:
            play["state"], play["why"] = "filled", "full bet"
            return
    lims = [tuple(x) for x in play["lims"]]
    seen = {ln: look(a, ln, novig) for ln, _, _ in lims}
    home = next(((ln, p, nm) for ln, p, nm in lims if seen.get(ln)), None)
    if not home:
        h = mp.hard_rock(a, play["mt"], play["sd"], mp.options(a)[2], screen) if first else None
        if h:
            f = f"{h['line']:+g}" if play["mt"] == "spread" else f"{h['line']:g}"
            play["state"], play["why"] = "manual", "Hard Rock"
            tg(best_line.add(f"{tag(a)} PLAY MANUAL - HARD ROCK has {f} ({h['price']:+d})\n{a['bet'].split(' (')[0]}\n{when(a)}\n"
               f"Novig does not list it. The bot is leaving this game to you.", a))
        elif first and not play.get("told"):
            play["told"] = True
            tg(f"{tag(a)} BOT IS WAITING - Novig does not list this yet\n{a['bet'].split(' (')[0]}\n{when(a)}\nIt bids the moment the line is up. You do nothing.")
        return
    ids = next((v for v in novig[1].values() if any(x.get("marketId") == seen[home[0]]["mid"] for x in v)), [])
    play["mids"] = sorted(set(play.get("mids") or []) | {x.get("marketId") for x in ids})
    e, top = mp.pin_edge(a, play["mt"], play["sd"], home[0], home[1], screen), home[1]
    if src(a) != "BM1" and e is not None:
        low = [(ln, worth(play, ln, p, screen), nm) for ln, p, nm in lims]
        mine = next(p for ln, p, _ in low if ln == home[0])
        if mine < top:
            play["events"] = (play["events"] + [[iso(now), f"edge {100 * e:+.1f}% at {100 * top:.1f}%: bidding {100 * mine:.1f}%"]])[-60:]
            e = (1 + e) * top / mine - 1 if mine >= LOW_P else e
        lims = [x for x in low if x[1] >= LOW_P] if mine >= LOW_P else lims
    if (e is None and not first) or (e is not None and e < min_edge(play)):
        play["events"].append([iso(now), "no bid: " + ("Pinnacle not readable" if e is None else f"edge {100 * e:+.1f}%")])
        play["events"] = play["events"][-60:]
        if first and not play.get("told"):
            play["told"] = True
            tg(f"{tag(a)} BOT IS WAITING - {'Pinnacle moved against it' if src(a) == 'BM1' else 'the edge is gone'}\n{a['bet'].split(' (')[0]}\n{when(a)}\nIt bids if the edge comes back. You do nothing.")
        return
    h = held(a, set(play["mids"]), positions, notes, sum(o.get("filled_qty") or 0 for o in play["orders"] if o.get("venue") != "prophetx"))
    if h:
        if "could not be read" in h and not first:
            return                            # try again next run
        if first:
            return refuse(store, play, h)
        return close(play, "ended", f"Stopped bidding: {h}.")
    orders = plan(lims, seen, left, a)
    if not orders:
        return
    if orders[-1].get("takes"):               # a take costs the fee: Pinnacle's edge must still be 2% with it
        e = mp.pin_edge(a, play["mt"], play["sd"], orders[-1]["line"], sm.novig_net(orders[-1]["p"]), screen)
        if e is not None and e < min_edge(play):
            play["events"] = (play["events"] + [[iso(now), f"no take: edge {100 * e:+.1f}% after Novig's fee"]])[-60:]
            orders = [dict(o, takes=False) for o in plan(lims, {ln: (dict(m, offers=[]) if m else m) for ln, m in seen.items()}, left, a)]
            low = (seen[orders[-1]["line"]]["offers"] if orders else [])
            if low and low[0][0] <= orders[-1]["p"] + 1e-6:      # bid one step under the offer, where it rests and pays nothing
                p = round(low[0][0] - GRID, 3)
                orders[-1].update(p=p, count=count_for(left, p))
            if not orders:
                return
    if src(a) != "BM1" and orders[-1]["line"] == home[0] and dict((x[0], x[1]) for x in lims).get(home[0], top) < top:
        orders[-1]["top"] = top                # below the alert's price only because of the edge: may be raised (pull)
    for o in orders:
        o["ms"] = int(min(left_ms, REST_MAX_MS)) if o["ms"] == BID_MS else int(min(o["ms"], left_ms))   # the bid rests to T-30; a hook take stays short
        why = send_order(store, play, o, datetime.now(timezone.utc))
        if why:
            if not play["orders"]:
                # Jan 1: the guard's record was busy. Nothing was reserved or sent, so the next run tries again, twice at most.
                if "intent sweep failed (ReservationRefused)" in why and play.get("busy", 0) < 2:
                    play["busy"] = play.get("busy", 0) + 1
                    play["events"] = (play["events"] + [[iso(now), "guard record busy, nothing sent: trying again"]])[-60:]
                    return
                return refuse(store, play, "the safety record stayed busy" if "intent sweep failed (ReservationRefused)" in why else why)
            play["fails"] = play.get("fails", 0) + 1
            if play["fails"] >= 3:
                close(play, "ended", f"The bid could not be put back up: {why}")
            return
        if o["state"] == "unknown":
            play["state"], play["why"] = "frozen", "an order may or may not have reached Novig"
            return tell_frozen(play)
        if not o.get("confirmed"):
            HOLD["on"] = True
            break
    play["state"], play["fails"] = "bidding", 0
    if not play.get("told_bet"):
        play["told_bet"] = play["told"] = True
        nv = [o for o in play["orders"] if o.get("venue") != "prophetx"]
        n = nv[-1]
        tot = sum(o["count"] * o["p"] for o in nv)
        win = sum(o["count"] * (1 - o["p"]) for o in nv)
        sure = all(o.get("confirmed") for o in nv)
        tg(f"{tag(a)} " + ("BOT HAS IT - you do nothing" if sure else "BOT SENT IT - your home PC has not confirmed it yet. Do not bet it yourself.") + f"\n{bet_at(a, n['line'])} on Novig at {pct(n['p'])} or better\nRisk ${tot:,.0f} to win ${win:,.0f}\n"
           f"{when(a)}\nIt takes what is there and bids for the rest. Fills follow.")


def refuse(store, play, why):
    """The bot is NOT betting this one and never will: Peter is told at once, so nothing is bet twice."""
    a = play["a"]
    play["state"], play["why"] = "refused", why
    mine = why.startswith("you already") or "already on this game" in why
    p = 1 / ee._dec(a["price_after_fee"] if a.get("price_after_fee") is not None else a["price"])
    note = f"{tag(a)} BOT DID NOT BET - {why}\n{a['bet'].split(' (')[0]}\n{when(a)}" + ("" if mine else f"\nPLAY MANUAL if you want it: {pct(p)} or better.")
    tg(note if mine else best_line.add(note, a))


# ------------------------------------------------------------------------------------------------- the day, the pause
def leg(o):
    """One filled order for grading. A Novig take left the wallet at the fill cost PLUS the fee, so both count."""
    p = o.get("p_net") or o["filled_usd"] * 100 / o["filled_qty"]
    if not o.get("takes"):
        return {"line": o["line"], "p": p, "dollars": o["filled_usd"]}
    return {"line": o["line"], "p": sm.novig_net(p), "dollars": round(o["filled_usd"] * sm.novig_net(p) / p, 2)}


def grade_all(store, finals, now):
    n = 0
    for play in store["plays"].values():
        if play.get("graded_utc") or not filled_usd(play) or any(not o.get("ended") for o in play["orders"]):
            continue
        if now < ee.ts(play["a"]["start_utc"]) + timedelta(hours=3):
            continue
        r = dict(play["a"], market=play["mt"], side=play["sd"],
                 legs=[leg(o) for o in play["orders"] if o.get("filled_qty")])
        try:
            if mp.grade(r, finals):
                play.update(graded_utc=iso(now), profit=r["profit"], results=[g["result"] for g in r["legs"]])
                n += 1
        except Exception:
            pass
    return n


def pause_state(store, now):
    """Why no new money may go out, or None. -$2,500 of graded results since the last restart latches it off."""
    res = (os.environ.get("EXEC_MISPRICE_RESUME") or "").strip()
    pa = store.get("paused_at")
    if pa and re.fullmatch(r"\d{4}-\d\d-\d\d", res) and res >= et_day(ee.ts(pa)) and res != store.get("resumed_with"):
        store.update(paused_at=None, count_from=iso(now), resumed_with=res)
        tg(f"{TAG} BOT BACK ON - you cleared the loss pause. The -${-LOSS_PAUSE:,.0f} count starts again from zero.")
    if not store.get("paused_at"):
        cum = sum(p["profit"] for p in store["plays"].values() if p.get("graded_utc") and p["graded_utc"] > (store.get("count_from") or ""))
        if cum <= LOSS_PAUSE + LOSS_SLACK:
            store["paused_at"] = iso(now)
            tg(f"{TAG} BOT PAUSED ITSELF - down ${-cum:,.0f}\nNo new bets until you turn it back on: set the GitHub variable "
               f"EXEC_MISPRICE_RESUME to that day's date, like {et_day(now)}.")
    if store.get("paused_at"):
        return f"the -${-LOSS_PAUSE:,.0f} loss pause is on"
    old = [p for p in store["plays"].values() if filled_usd(p) and not p.get("graded_utc") and now > ee.ts(p["a"]["start_utc"]) + timedelta(hours=36)]
    if old:
        return "an old bet has no final score yet, so the loss count is not known"
    return None


def day(store, now):
    d = et_day(now)
    ps = [p for p in store["plays"].values() if p["day"] == d and (p["orders"] or p["state"] in OPEN)]
    return len(ps), sum(at_risk(p) or (0 if p["orders"] else full(p) * risk_full(p["lims"][0][1])) for p in ps)


def one_game(x, y):
    """The same game: same teams, starts within 18 hours. Not the UTC date - 7 PM ET IS midnight UTC, so a start moved a few
    minutes across it read as a different game (found by the test at 12:54 PM, Dec 24)."""
    return x["game"] == y["game"] and abs((ee.ts(x["start_utc"]) - ee.ts(y["start_utc"])).total_seconds()) < 18 * 3600


def new_signals(alerts, store, now):
    """MISPRICE signals (the ones Peter's phone gets) not yet handled, oldest first; one per game + market, as the alert."""
    done = [p["a"] for p in store["plays"].values() if src(p["a"]) != "BM1"]
    out = []
    for a in sorted((x for x in alerts if isinstance(x, dict)), key=lambda x: str(x.get("alert_utc") or "")):
        t, st = ee.ts(a.get("alert_utc")), ee.ts(a.get("start_utc"))
        if not t or not st or st <= now or t > now or (now - t).total_seconds() > ee.PUSH_MAX_LAG_S:
            continue
        if not ee.is_misprice(a) or ee.bucket((st - t).total_seconds() / 3600) != ee.PUSH_BUCKET:
            continue
        if not any(d.get("kind") == a.get("kind") and one_game(d, a) for d in done):
            done.append(a)
            out.append(a)
    return out


def retry_signal(store, team, now):
    """Jan 1, 2027 (Peter: "I want the bot to do it"): HIS button (misprice-live.yml, input `retry` = a team). One play the bot refused,
    with no order ever recorded and more than 30 minutes to the start, is handed back as a new signal: take_signal() and work() then judge
    it again under every limit, hold and price rule. Anything else is left alone, and he is told why."""
    team = team.strip().lower()
    m = [(k, p) for k, p in store["plays"].items() if team and team in p["a"]["game"].lower()
         and ee.ts(p["a"]["start_utc"]) - now > timedelta(minutes=STOP_MIN)]
    ok = [(k, p) for k, p in m if p["state"] == "refused" and not p["orders"]]
    if len(ok) != 1 or len(m) != 1:
        tg(f"{TAG} NOTHING TO TRY AGAIN - " + ("more than one play matches that name" if len(m) > 1 else "the bot already has or had that play"
                                               if m else "no upcoming play the bot gave up on matches that name") + ". Nothing was sent.")
        return []
    k, p = ok[0]
    del store["plays"][k]
    return [p["a"]]


def take_signal(store, a, now, paused):
    """Open a play for a new signal, or refuse it with the reason. Returns the play."""
    a = {k: a.get(k) for k in KEEP}
    play = {"a": a, "day": et_day(now), "seen_utc": iso(now), "orders": [], "events": [], "state": "waiting", "key": None, "lims": []}
    n, risk = day(store, now)
    other = any(one_game(p["a"], a) and (p["orders"] or p["state"] in OPEN + ("manual",))
                for p in store["plays"].values())
    store["plays"][sig_id(a)] = play
    try:
        play["mt"], play["sd"], lims = limits(a)
        play["key"] = ex.derive_key(a)
    except Exception:
        lims = []
    play["lims"] = [list(x) for x in lims]
    why = (f"{paused}" if paused else "the bot is already on this game" if other
           else "the bet could not be read" if not lims or not play["key"]
           else "the price is worse than -130" if lims[0][1] > CAP_P + 1e-9
           else f"10 plays already today" if n >= MAX_PLAYS
           else "the day's risk limit is reached" if risk + full(play) * risk_full(lims[0][1]) > DAILY_RISK else None)
    if why:
        refuse(store, play, why)
    return play


def bm1_fresh(store, now):
    """BM1 live-market signals not handled yet: at most 30 minutes old and more than 30 minutes before the start."""
    try:
        import bm1_signal
        sigs = bm1_signal.live_signals()
    except Exception as e:
        print(f"misprice bot: BM1 signals unreadable ({type(e).__name__})")
        return []
    out = []
    for a in sigs:
        t, st = ee.ts(a.get("alert_utc")), ee.ts(a.get("start_utc"))
        if t and st and t <= now and (now - t).total_seconds() <= ee.PUSH_MAX_LAG_S and st - now > timedelta(minutes=STOP_MIN) \
                and bm1_id(a) not in (store.get("bm1_told") or {}) and sig_id(a) not in store["plays"]:
            out.append(a)
    return out


def bm1_split(sigs, now):
    """(Peter's by hand at Hard Rock, the exchange plays). A play no exchange prices is never the bot's."""
    import bm1_signal
    home = now >= ee.ts(bm1_signal.HR_FROM)
    hr = [a for a in sigs if a.get("hr_best") and home]
    return hr, [a for a in sigs if a not in hr and a.get("price") is not None]


def sig_id(a):
    return f"{a['alert_utc']}|{a['game']}|{a['bet']}"


def bm1_id(a):
    return f"{a['game']}|{a['start_utc'][:10]}|{a['side']}"


def bm1_hr_text(a):
    x = f"{int(a['price_after_fee']):+d} after fees" if a.get("price") is not None else "not listed"
    return (f"[BM1] PLAY MANUAL - HARD ROCK HAS THE BEST PRICE\nBet: {a['hr_bet'].split(' (')[0]} at Hard Rock\n"
            f"Take it at {int(a['hr_price']):+d} or better - don't chase worse\n{when(a)}\n"
            f"Best exchange price: {x}. The bot is leaving this one to you.")


def bm1_text(a):
    p = 1 / ee._dec(a["price"])
    return (f"[BM1] PLAY MANUAL - the bot is off\nBet: {a['bet'].split(' (')[0]} on {'ProphetX' if a['book_key'] == 'prophetx' else 'Novig'}\n"
            f"Take it at {pct(p)} or better - don't chase worse\n{when(a)}\n"
            f"Hard Rock had {a.get('hr_bet')}. NFL totals only. Not proven yet.")


def bm1_tell(store, now, bot=False):
    """One Telegram per play Peter bets by hand: Hard Rock's best prices always, the exchange plays while the bot switch is off.
    Written down before it is sent. Returns how many."""
    n = 0
    hr, ex_ = bm1_split(bm1_fresh(store, now), now)
    for a in hr + ([] if bot else ex_):
        store.setdefault("bm1_told", {})[bm1_id(a)] = iso(now)
        if not save(store):
            print("misprice bot: BM1 notice not sent - its record could not be saved")
            return n
        tg(best_line.add(bm1_hr_text(a), dict(a, bet=a["hr_bet"])) if a in hr else best_line.add(bm1_text(a), a))
        n += 1
    return n


def ask_status():
    """Have the home PC read order results now rather than at its next 5-minute turn (read-only job; same credential)."""
    try:
        book_live._gh("POST", f"https://api.github.com/repos/{book_live.NV_REPO}/actions/workflows/novig-order-status.yml/dispatches",
                      {"ref": "main"}, tok=book_live._dispatch_token())
        return True
    except Exception:
        return False


def main():
    now = datetime.now(timezone.utc)
    off = why_off()
    store, why = registry.read_json(OUT)
    if not isinstance(store, dict):
        if why != "http 404":
            print(f"misprice bot: store unreadable ({why}) - nothing sent")
            return 1
        store = {}
    store.setdefault("plays", {})
    k = bm1_tell(store, now, bot=BM1_ON and not off)
    if k:
        print(f"misprice bot: {k} BM1 notice(s) for a play by hand")
    if off and not any(p["state"] in OPEN or (filled_usd(p) and not p.get("graded_utc")) for p in store["plays"].values()):
        print(f"misprice bot: OFF ({off}); nothing to follow")
        return 0
    was = json.dumps(store, sort_keys=True)
    alerts = json.load(open("alerts.json")).get("alerts") or []
    live = [p for p in store["plays"].values() if any(not o.get("ended") for o in p["orders"])
            and now < ee.ts(p["a"]["start_utc"]) + timedelta(days=3)]
    venue = (None, None)
    if live:
        if any(now > ee.ts(o["ends"]) for p in live if p["state"] != "frozen" for o in p["orders"] if not o.get("ended")) and book_live._dispatch_token():
            if ask_status():
                time.sleep(45)
        venue, vwhy = nvr.load_venue()
        if venue[0] is None:
            print("misprice bot: home PC results unreadable - open orders keep their hold")
        for p in live:
            sync(p, venue, now)
        HOLD["on"] = any(o.get("cid") and o["cid"] not in (venue[0] or {}) and now - ee.ts(o["utc"]) < timedelta(minutes=30)
                         for p in live for o in p["orders"])
    try:
        import finals
        grade_all(store, finals, now)
    except Exception as e:
        print(f"misprice bot: grading skipped ({type(e).__name__})")
    paused = pause_state(store, now)
    fresh = []
    if off or paused:                        # off means nothing of ours is resting: a bid that now lives for hours is pulled
        for p in live:
            pull(p, venue[0], None, now, force="the bot is off" if off else "the bot paused itself")
    if not off:
        book_live.set_exposure(day(store, now)[1])
        px_live.set_bot_orders(px_ids(store))   # the bot's ProphetX orders = this lane's own takes (none while EXEC_MISPRICE_PX is off)
        fresh = new_signals(alerts, store, now)
        fresh += bm1_split(bm1_fresh(store, now), now)[1] if BM1_ON else []
        if (os.environ.get("MP_RETRY") or "").strip():
            again = retry_signal(store, os.environ["MP_RETRY"], now)
            print(f"misprice bot: Peter's retry button, {len(again)} play(s) handed back")
            fresh += again
        for a in fresh:
            take_signal(store, a, now, paused)
        todo = [p for p in store["plays"].values() if p["state"] in OPEN]
        if fresh and not save(store):
            print("misprice bot: store not writable - nothing sent")
            for a in fresh:
                tg(f"{tag(a)} BOT DID NOT BET - its record could not be saved\n{a['bet'].split(' (')[0]}\n{when(a)}\nPLAY MANUAL if you want it.")
            return 1
        if todo and paused:
            for p in todo:
                if not any(not o.get("ended") for o in p["orders"]):
                    close(p, "ended", f"Stopped: {paused}.")
        elif todo:
            novig = None
            try:
                novig = catalog(now, max(ee.ts(p["a"]["start_utc"]) for p in todo))
            except Exception as e:
                print(f"misprice bot: Novig's board unreadable ({type(e).__name__}) - tried again next run")
            positions, notes, screen = ex.novig_positions(), registry.manual_notes(), fresh_screen(now)
            try:
                for p in todo:
                    bm1_off = src(p["a"]) == "BM1" and not BM1_ON       # its own switch: off means its bid comes down
                    pull(p, venue[0], screen, now, force="BM1 is switched off" if bm1_off else None)
                    if bm1_off:
                        if not any(not o.get("ended") for o in p["orders"]):
                            close(p, "ended", "Stopped: BM1 is switched off.")
                        continue
                    work(store, p, novig, screen, positions, notes, datetime.now(timezone.utc))
            except Stop as e:
                tg(f"{TAG} BOT STOPPED THIS RUN - {e}. Check Novig.")
                print("misprice bot: stopped - record not saved")
                return 1
    ok = True
    if json.dumps(store, sort_keys=True) != was:
        ok = save(store)
        registry.put_json(COPY, store, message="misprice bot copy")
    P = store["plays"].values()
    print(f"misprice bot: {'OFF (' + off + ')' if off else 'ON'}; {len(fresh)} new signal(s), {sum(p['state'] in OPEN for p in P)} working, "
          f"{sum(1 for p in P if filled_usd(p))} with a fill, {sum(p['state'] == 'frozen' for p in P)} frozen; write {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1


def failed():
    """A crash while switched on: the alert told Peter to wait for the bot, so a new signal never ends in silence."""
    if why_off():
        return
    try:
        for a in new_signals(json.load(open("alerts.json")).get("alerts") or [], {"plays": {}}, datetime.now(timezone.utc)):
            tg(f"{TAG} BOT HIT AN ERROR\n{a['bet'].split(' (')[0]}\n{when(a)}\nCheck Novig for an open bid before betting this yourself.")
    except Exception:
        pass


def check():
    """Readiness, with every real dependency read and NOTHING sent. Log: yes / no and counts only."""
    now, bad = datetime.now(timezone.utc), 0

    def say(name, good, note=""):
        nonlocal bad
        bad += not good
        print(f"CHECK {'ok ' if good else 'NO '} {name}" + (f" ({note})" if note else ""))
    for v in ("EXEC_LIVE", "EXEC_MISPRICE_LIVE", "EXEC_NOVIG_SUBMIT", "EXEC_UNIT_LEDGER"):
        print(f"CHECK switch {v}: {'on' if on(v) else 'off'}")
    say("lock names misprice", ex.only_lane() == LANE)
    say("Novig submit and one-unit guard are on", on("EXEC_NOVIG_SUBMIT") and on("EXEC_UNIT_LEDGER"))
    say("order credential present", bool(book_live._dispatch_token()))
    try:
        r = book_live._gh("GET", f"https://api.github.com/repos/{book_live.NV_REPO}/actions/workflows/{book_live.NV_WORKFLOW}", tok=book_live._dispatch_token())
        say("order credential reaches the home PC's job", r[0] == 200 and r[1].get("state") == "active")
    except Exception as e:
        say("order credential reaches the home PC's job", False, type(e).__name__)
    st, _ = px_live.stop_state()
    say("STOP switch readable and not on", st in (None, "GO"), str(st))
    try:
        say("daily-stop read (ProphetX login)", bool(px_live.login()) and px_live.trades() is not None)
    except Exception as e:
        say("daily-stop read (ProphetX login)", False, type(e).__name__)
    if PX_ON:                                                     # Dec 31: a different login from the one above; without it every ProphetX take was skipped
        try:
            scr = json.load(open("odds_screen.json"))
            g = next(g for g in scr["games"] if ((g["books"].get("prophetx") or {}).get("t") or {}).get("Under") and g["lg"] in ("NFL", "NBA", "NHL") and ee.ts(g["start"]) > now + timedelta(hours=1))
            ln = float(g["books"]["prophetx"]["t"]["Under"][0])
            a = {"bet": f"Under {ln:g} (-110)", "sport": g["lg"], "game": f"{g['away']} @ {g['home']}", "start_utc": g["start"], "alert_utc": iso(now), "price": -110, "price_after_fee": -110, "book_key": "prophetx"}
            mt, sd, _ = limits(a)
            r = bc.px_check(a, mt, sd, ln, PX_CAP_AM, lm.split_teams(a["game"]))
            say("ProphetX offers readable on a real game", r.get("status") == "ok", str(r.get("status")))
        except Exception as e:
            say("ProphetX offers readable on a real game", False, type(e).__name__)
    pos = ex.novig_positions()
    say("Novig positions fresh from the home PC", pos is not None, "" if pos is None else f"{len(pos)} open")
    n = registry.manual_notes()
    say("hand-logged bets readable", n is not None, "" if n is None else f"{len(n)}")
    v, _ = nvr.load_venue()
    say("home PC order results readable", v[0] is not None, "" if v[0] is None else f"{len(v[0])}")
    import review_store_registry as rs
    s, _ = rs.RegistryStore(registry).read()
    say("one-unit guard's ledger readable and seeded", bool(s) and s.get("seeded") is True)
    say("store writable", registry.put_json("registry/misprice_live_check.json", {"utc": iso(now)}, message="misprice bot check"))
    say("odds screen fresh", fresh_screen(now) is not None)
    say("Telegram configured", bool((os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip() and (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()))
    try:      # the real planner on Novig's real books, for made-up alerts at Novig's own lines
        scr = json.load(open("odds_screen.json"))
        gs = [g for g in scr["games"] if ee.ts(g["start"]) > now + timedelta(hours=1)]
        novig = catalog(now, max(ee.ts(g["start"]) for g in gs))
        tried = good = 0
        for g in gs:
            q = ((g["books"].get("novig") or {}).get("t") or {}).get("Under")
            if not q or tried >= 15:
                continue
            for d in (0, -.5):
                a = {"bet": f"Under {float(q[0]) + d:g} (-110)", "sport": g["lg"], "game": f"{g['away']} @ {g['home']}", "start_utc": g["start"],
                     "alert_utc": iso(now), "price": -110, "price_after_fee": -110, "book_key": "prophetx"}
                _, _, L = limits(a)
                o = plan(L, {ln: look(a, ln, novig) for ln, _, _ in L}, 1.0)
                tried += 1
                good += bool(o) and all(abs(x["p"] / GRID - round(x["p"] / GRID)) < 1e-6 and x["p"] <= CAP_P for x in o) \
                    and sum(share_of(x["count"], x["p"]) for x in o) <= 1 + 1e-9 and bool(ex.derive_key(a))
        say("orders built on real Novig markets", tried > 0 and good == tried, f"{good} of {tried}")
    except Exception as e:
        say("orders built on real Novig markets", False, type(e).__name__)
    print(f"CHECK result: {'READY' if not bad else str(bad) + ' PROBLEM(S)'}; real orders {'ON' if not why_off() else 'OFF - ' + why_off()}")
    return 0 if not bad else 1


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(check())
    try:
        rc = main()
    except Exception as e:
        rc = 1
        print(f"misprice bot: FAILED ({type(e).__name__})")
        failed()
    sys.exit(rc)
