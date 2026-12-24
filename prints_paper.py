#!/usr/bin/env python3
"""
EXECUTED PRINTS vs RESTING DEPTH - forward paper test (pre-registered by Muse, Peter's GO Dec 20, 2026; build request
"BUILD REQUEST: executed prints forward paper tracker"). PAPER ONLY: no bets, no production setting, no lane, zero
credit, no backfill. The pre-registration governs; where this implementation differs it says so here and in the report.

Per poll (prints-paper.yml, every 10 minutes):
  1. KALSHI trade tape. Lists open game markets in our series (moneyline, spread, total; NFL, NCAAF, NBA, NCAAB, NHL),
     and reads GET /markets/trades?ticker=..&min_ts=.. only for markets whose traded volume moved since the last poll.
     Taker side = the tape's own `taker_side` field (yes/no) - CONFIRMED by the venue, never inferred.
  2. Each trade's notional = contracts x the price of the side TAKEN. At or above the floor (5,000; NBA and NCAAB
     2,500), at least 60 minutes before start, it is a LARGE PRINT and gets a ladder rung (5,000 steps; basketball's
     2,500-4,999 rung 0; 30,000+ in 5,000 steps as far as the data reaches).
  3. SIGNAL = the first large print per fixture + market + side (fixture = normalized teams + start_utc). Records venue,
     fixture key, market, side, line, executed price raw and after fee (Kalshi taker fee 0.07 x p x (1-p) per contract,
     rounded up to the cent), notional, rung, venue trade timestamp, first-seen timestamp, taker flag.
  4. Breakdown (never a filter): cumulative same-side executed volume in the 60 minutes after the first large print.
  5. Head-to-head vs RESTING DEPTH (liquidity monitor alerts, liquidity/ + liquidity-extra/): a pregame depth alert on
     the same fixture + market alerted no later than 60 minutes after the print -> same side AGREE, other side CONFLICT,
     both sides BOTH, none PRINTS ONLY. Re-evaluated until the 60-minute window closes.
  6. Grading at settlement from Kalshi's own market result (yes/no) for the traded contract: flat 1.00u at the after-fee
     price (win pays 1/p - 1, loss -1).
NOVIG (added Dec 20 per Muse's 13:08Z answer, before the Dec 21 forward start): the public per-market trade list
GET /v3/public/catalog/markets/{id}/trades (the same read accum_trades.py captures), for open MONEY / SPREAD / TOTAL
markets whose catalog volume moved since the last poll. Each print is recorded as printed: side = the print's own
outcomeId, price = its price, notional = qty / 100 x price (1 Novig contract pays 1c). The taker's direction is NOT
confirmed by the venue -> every Novig signal is flagged "taker side unconfirmed". Pregame Novig charges no fee
(fee "charged: WHEN_LIVE"), so after-fee = raw for these >= 60-minute-pregame prints. Graded from Novig's own settled
outcome status. Novig signals are their own record (key prefixed "novig|"), never merged with a Kalshi signal.
ProphetX: no public market-wide trade history exists in the APIs we hold (its trade endpoints return only OUR
account's trades) -> recorded as "tape unavailable", never estimated.
State and log: private registry prints/ (state.json, signals.json, failures.json) - NOT Muse's hidden_files, which this
workflow cannot reach. Public log: counts only.
"""
import json
import math
import os
import sys
import time
from collections import ChainMap
from datetime import datetime, timedelta, timezone

os.environ.setdefault("LIQ_LEAGUES", "NFL,NCAAF,NBA,NHL,NCAAB")
import liquidity_monitor as lm   # noqa: E402

LEAGUES = ("NFL", "NCAAF", "NBA", "NHL", "NCAAB")
BASKETBALL = ("NBA", "NCAAB")
PRE_START_S = 3600
WINDOW_S = 3600
STATE, SIGNALS, FAILURES = "prints/state.json", "prints/signals.json", "prints/failures.json"
UNAVAILABLE = {"prophetx": "ProphetX tape unavailable (API exposes only our own account's trades)"}
NOVIG_FLAG = "taker side unconfirmed (Novig prints carry no taker direction)"
MAX_TICKERS = int(os.environ.get("PRINTS_MAX_TICKERS", "") or "400")
BUDGET_S = float(os.environ.get("PRINTS_BUDGET_S", "") or "300")
NOVIG_BUDGET_S = float(os.environ.get("PRINTS_NOVIG_BUDGET_S", "") or "90")


def floor_for(league):
    return 2500.0 if league in BASKETBALL else 5000.0


def rung(notional, league):
    """Ladder rung label: '2.5-5k' (basketball), '5-10k', '10-15k', ... '25-30k', '30-35k', '35-40k', ... (5k steps)."""
    if notional < floor_for(league):
        return None
    if notional < 5000:
        return "2.5-5k"
    lo = int(notional // 5000) * 5
    return f"{lo}-{lo + 5}k"


def kalshi_fee(p):
    """Kalshi taker fee per contract: 0.07 x p x (1-p), rounded UP to the cent."""
    return math.ceil(0.07 * p * (1 - p) * 100 - 1e-9) / 100


def after_fee(p):
    return round(min(0.9999, p + kalshi_fee(p)), 4)


def american(p):
    if not p or not 0 < p < 1:
        return None
    return round(-100 * p / (1 - p)) if p >= 0.5 else round(100 * (1 - p) / p)


def ts(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fixture_key(league, teams, start):
    norm = sorted(" ".join(sorted(lm.toks(t, league))) for t in teams)
    return f"{league}|{'/'.join(norm)}|{iso(start)}"


# Dec 20 (Peter via Muse, Cleveland @ NY Giants: Cleveland +2.5 printed ~$164K on the Kalshi tape while the Board's
# resting record leaned Giants): EXECUTED money as its own Board record. Every print at or above the floor before
# start is summed per fixture + market + side + line, per venue. Kept in prints/executed.json, read by
# standing_depth.py for the Bets Board. A record only - it never creates, changes or filters a paper signal.
EXEC = {"meta": {}, "items": {}}
EXECUTED = "prints/executed_v2.json"   # v2 Dec 21: v1 used Kalshi's start + 3h and summed in-play prints


def note_exec(venue, league, teams, game, st, market, side, line, notional, t, flag):
    since = EXEC["meta"].get("since")
    if notional < floor_for(league) or t >= st or since is None:
        return
    if EXEC["meta"].get("mode") == "seed" and t >= since:
        return
    if EXEC["meta"].get("mode") != "seed" and t < since:
        return
    fk = fixture_key(league, teams, st)
    k = f"{venue}|{fk}|{market}|{side}|{line}"
    x = EXEC["items"].setdefault(k, {"venue": venue, "fixture": fk, "league": league, "teams": list(teams), "game": game,
                                     "start_utc": iso(st), "market": market, "side": side, "line": line,
                                     "usd": 0.0, "prints": 0, "first_utc": iso(t), "last_utc": iso(t), "flag": flag})
    x["usd"] = round(x["usd"] + notional, 2)
    x["prints"] += 1
    x["first_utc"] = min(x["first_utc"], iso(t))
    x["last_utc"] = max(x["last_utc"], iso(t))


def price_of(x, side):
    for k in (f"{side}_price_dollars", f"{side}_price"):
        v = x.get(k)
        if v is not None:
            v = float(v)
            return v / 100 if v > 1 else v
    return None


KALSHI_OCC_OFFSET_S = 3 * 3600


def kstart(mk):
    """Kalshi's REAL start. Dec 21: its occurrence_datetime is the start + 3 hours (measured against the other venues'
    start on 270 games: NFL 154/154, NBA 76, NCAAB, NCAAF and NHL all exactly +3.0h). Read raw, the 60-minute-pregame
    rule let prints up to 2 hours INTO the game count, and the executed record summed in-play prints."""
    st = lm.k_start(mk)
    return None if st is None else st - KALSHI_OCC_OFFSET_S


def side_of(kind, label, teams, league, taker, strike):
    """(side, line) TAKEN by a Kalshi trade - the liquidity monitor's own mapping (kalshi_rows)."""
    mt = lm.K_MTYPE[kind]
    if mt == "total":
        over_yes = "under" not in (label or "").lower()
        side = ("OVER" if over_yes else "UNDER") if taker == "yes" else ("UNDER" if over_yes else "OVER")
        return side, strike
    t = lm.team_side(label, teams, league) if teams else None
    if t is None:
        return None, None
    side = t if taker == "yes" else 1 - t
    line = None
    if mt == "spread" and strike is not None:
        line = -strike if taker == "yes" else strike
    return side, line


def side_name(sig):
    s = sig["side"]
    if sig["market"] == "total":
        return f"{s} {sig['line']:g}" if sig.get("line") is not None else s
    team = sig["teams"][s] if isinstance(s, int) and 0 <= s < 2 else str(s)
    return f"{team} {sig['line']:+g}" if sig["market"] == "spread" and sig.get("line") is not None else team


# ---------------------------------------------------------------- Kalshi tape
def kalshi_markets(now_s):
    """Open game markets in our series: [(league, kind, event, market)] for games not yet started (or within 4h)."""
    out = []
    for s, (league, kind) in lm.K_SERIES.items():
        if league not in LEAGUES:
            continue
        try:
            evs = lm.k_paged("/events", "events", {"series_ticker": s, "status": "open", "with_nested_markets": "true",
                                                   "limit": 200})
        except Exception as ex:
            raise RuntimeError(f"Kalshi events {s}: {type(ex).__name__}") from ex
        for ev in evs:
            for mk in ev.get("markets") or []:
                st = kstart(mk)
                if st is not None and st < now_s - 4 * 3600:
                    continue
                out.append((league, kind, ev, mk))
    return out


def volume(mk):
    for k in ("volume_fp", "volume"):
        v = mk.get(k)
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return None


def kalshi_trades(ticker, min_ts):
    return lm.k_paged("/markets/trades", "trades", {"ticker": ticker, "min_ts": int(min_ts), "limit": 1000})


# ---------------------------------------------------------------- Novig prints
def novig_catalog(now_s):
    """Open two-way MONEY/SPREAD/TOTAL markets in our leagues starting between 4h ago and two days out:
    [(league, event, market)]."""
    lo, hi = int((now_s - 4 * 3600) * 1000), int((now_s + 2 * 86400) * 1000)
    evs = lm.n_paged("/v3/public/catalog/events", {"startsAfter": lo, "startsBefore": hi, "limit": 5000})
    mks = lm.n_paged("/v3/public/catalog/markets", {"startsAfter": lo, "startsBefore": hi, "limit": 5000})
    ev_by = {}
    for e in evs:
        lg = lm.N_LEAGUE.get((e.get("league") or "").upper().strip())
        if lg in LEAGUES and e.get("eventId"):
            ev_by[e["eventId"]] = (lg, e)
    out = []
    for m in mks:
        if m.get("eventId") in ev_by and lm.N_MTYPE.get((m.get("marketType") or "").upper()) \
                and len(m.get("outcomes") or []) == 2 and m.get("marketId"):
            lg, e = ev_by[m["eventId"]]
            out.append((lg, e, m))
    return out


def novig_side(mtype, name, teams, league, strike):
    """(side, line) of a Novig outcome - the liquidity monitor's own mapping (novig_rows)."""
    if mtype == "total":
        n = (name or "").lower()
        return ("OVER" if "over" in n else "UNDER" if "under" in n else None), lm.num(strike)
    side = lm.team_side(name or "", teams, league) if teams else None
    if side is None:
        return None, None
    line = None
    if mtype == "spread":
        line = lm.signed_num(name)
        if line is None and lm.num(strike) is not None:
            line = lm.num(strike) if side == 1 else -lm.num(strike)
    return side, line


def process_novig(trades, league, ev, mk, signals, now_s, last):
    """One Novig market's prints newer than `last` = [max ts ms, [tradeIds at that ts]]. Returns (new signals,
    large prints, new last)."""
    teams = lm.split_teams(ev.get("description") or mk.get("description") or "")
    st = (ev.get("startsTs") or mk.get("startsTs") or 0) / 1000
    mtype = lm.N_MTYPE.get((mk.get("marketType") or "").upper())
    outs = {o.get("outcomeId"): o for o in mk.get("outcomes") or []}
    fresh = [x for x in trades if (x.get("ts") or 0) > last[0]
             or ((x.get("ts") or 0) == last[0] and x.get("tradeId") not in last[1])]
    if trades:
        mx = max(x.get("ts") or 0 for x in trades)
        if mx >= last[0]:
            last = [mx, [x.get("tradeId") for x in trades if (x.get("ts") or 0) == mx]]
    if not teams or not st or not mtype:
        return 0, 0, last
    new = large = 0
    for x in sorted(fresh, key=lambda x: x.get("ts") or 0):
        o = outs.get(x.get("outcomeId"))
        try:
            p, q, t = float(x.get("price")), float(x.get("qty") or 0) / 100.0, x["ts"] / 1000
        except (TypeError, ValueError, KeyError):
            continue
        if o is None or not 0 < p < 1 or not q:
            continue
        side, line = novig_side(mtype, o.get("name"), list(teams), league, mk.get("strike"))
        if side is None:
            continue
        notional = q * p
        fk = fixture_key(league, teams, st)
        key = f"novig|{fk}|{mtype}|{side}|{line}"
        sig = signals.get(key)
        if sig and sig["trade_ts"] < t <= sig["trade_ts"] + WINDOW_S:
            sig["vol60"] = round(sig.get("vol60", 0.0) + notional, 2)     # breakdown only
        note_exec("novig", league, list(teams), ev.get("description"), st, mtype, side, line, notional, t, NOVIG_FLAG)
        if notional < floor_for(league) or t > st - PRE_START_S:
            continue
        large += 1
        if sig:
            continue
        signals[key] = {
            "venue": "novig", "fixture": fk, "league": league, "teams": list(teams), "game": ev.get("description"),
            "date": datetime.fromtimestamp(st, lm.ET).date().isoformat(), "start_utc": iso(st),
            "market": mtype, "side": side, "line": line, "market_id": mk["marketId"], "outcome_id": o["outcomeId"],
            "taker": None, "taker_flag": NOVIG_FLAG, "price_raw": round(p, 4), "price_after_fee": round(p, 4),
            "american_after_fee": american(p), "notional": round(notional, 2), "contracts": q,
            "rung": rung(notional, league), "trade_utc": iso(t), "trade_ts": t, "take_id": x.get("takeId"),
            "first_seen_utc": iso(now_s), "vol60": 0.0, "depth": None, "result": None, "units": None,
            "recovered": False}
        new += 1
    return new, large, last


def novig_poll(state, signals, now_s, fails, failed):
    """Read Novig prints for markets whose volume moved. Forward only: the first Novig poll records volumes and a
    start time and reads nothing. Returns (markets, changed, reads, unread, large, new)."""
    t0 = time.time()
    mkts = novig_catalog(now_s)
    nvol, nlast = state.get("nvol") or {}, state.get("nlast") or {}
    since_ms = state.get("novig_since_ms")
    first = since_ms is None
    if first:
        since_ms = int(now_s * 1000)
        nvol = {m["marketId"]: float(m.get("volume") or 0) for _, _, m in mkts}
    changed = [] if first else [(lg, e, m) for lg, e, m in mkts if float(m.get("volume") or 0) > nvol.get(m["marketId"], 0)]
    reads = unread = large = new = 0
    for i, (lg, e, m) in enumerate(sorted(changed, key=lambda r: r[2].get("startsTs") or 9e15)):
        if time.time() - t0 > NOVIG_BUDGET_S:
            unread = len(changed) - i              # volume unrecorded -> re-read next run (dedupe by nlast)
            break
        mid = m["marketId"]
        try:
            tr = lm.n_paged(f"/v3/public/catalog/markets/{mid}/trades", {"limit": 1000})
            reads += 1
        except Exception as ex:
            fails.append({"run_utc": iso(now_s), "stage": f"novig trades {mid}", "error": type(ex).__name__})
            unread += 1
            continue
        before = set(signals)
        a, b, nlast[mid] = process_novig(tr, lg, e, m, signals, now_s, nlast.get(mid) or [since_ms, []])
        if failed:
            for k in set(signals) - before:
                signals[k]["recovered"] = True
        new += a
        large += b
        nvol[mid] = float(m.get("volume") or 0)
    live = {m["marketId"] for _, _, m in mkts}
    state.update({"novig_since_ms": since_ms, "nvol": {k: v for k, v in nvol.items() if k in live},
                  "nlast": {k: v for k, v in nlast.items() if k in live or (v[0] or 0) > (now_s - 3 * 86400) * 1000}})
    return len(mkts), len(changed), reads, unread, large, new


# ---------------------------------------------------------------- resting-depth comparison
def depth_alerts():
    out = []
    for d in (lm.OUT_DIR, "liquidity-extra"):
        try:
            with open(os.path.join(d, "alerts.json")) as f:
                a = json.load(f)
            out += a if isinstance(a, list) else a.get("alerts") or []
        except Exception:
            pass
    out = [a for a in out if not a.get("artifact") and a.get("teams") and a.get("side") is not None]
    # alerts store moneyline/spread sides as team NAMES spelled per venue; compare as indexes (Dec 20 bug fix)
    res = []
    for a in out:
        s = a.get("side")
        if a.get("market") != "total" and not isinstance(s, int):
            t = lm.team_side(str(s), list(a["teams"]), a.get("league"))
            if t is None:
                continue
            a = dict(a, side=t)
        res.append(a)
    return res


def depth_state(sig, alerts):
    """AGREE / CONFLICT / BOTH / PRINTS ONLY against the resting-depth record (pregame alerts on the same fixture +
    market, alerted no later than 60 minutes after the print)."""
    me = {"league": sig["league"], "date": sig["date"], "teams": sig["teams"], "market": sig["market"],
          "side": sig["side"], "line": sig.get("line")}
    cut = sig["trade_ts"] + WINDOW_S
    same = other = False
    for a in alerts:
        if a.get("market") != sig["market"] or a.get("league") != sig["league"]:
            continue
        t, st = ts(a.get("alerted_utc")), ts(a.get("start_utc"))
        if t is None or t > cut or (st is not None and t >= st):
            continue
        how = lm.same_game(me, a)
        if not how:
            continue
        if lm.same_side(me, a, how, check_line=sig["market"] != "moneyline"):
            same = True
        elif not lm.same_side(me, a, how, check_line=False):
            if sig["market"] == "spread" and a.get("line") is not None and sig.get("line") is not None \
                    and abs(a["line"] + sig["line"]) > 1e-9:
                continue
            if sig["market"] == "total" and a.get("line") is not None and sig.get("line") is not None \
                    and abs(a["line"] - sig["line"]) > 1e-9:
                continue
            other = True
    return "BOTH" if same and other else "AGREE" if same else "CONFLICT" if other else "PRINTS ONLY"


# ---------------------------------------------------------------- one poll
def process_trades(trades, league, kind, ev, mk, signals, now_s, seen):
    """Turn one market's new trades into signals / 60-minute volume. Returns (new signals, large prints)."""
    teams = lm.split_teams(ev.get("title", ""))
    st = kstart(mk)
    if not teams or st is None:
        return 0, 0
    label = mk.get("yes_sub_title") or mk.get("subtitle") or mk.get("title") or mk.get("ticker")
    strike = lm.num(mk.get("floor_strike"))
    new = large = 0
    for x in sorted(trades, key=lambda x: x.get("created_time") or ""):
        tid = x.get("trade_id")
        if not tid or tid in seen:
            continue
        seen[tid] = int(ts(x.get("created_time")) or now_s)   # Dec 24: the TRADE time - pruned against the next read point
        taker = x.get("taker_side")
        t = ts(x.get("created_time"))
        n = float(x.get("count_fp") or x.get("count") or 0)
        if taker not in ("yes", "no") or t is None or not n:
            continue
        p = price_of(x, taker)
        if p is None or not 0 < p < 1:
            continue
        side, line = side_of(kind, label, list(teams), league, taker, strike)
        if side is None:
            continue
        notional = n * p
        fk = fixture_key(league, teams, st)
        key = f"{fk}|{lm.K_MTYPE[kind]}|{side}|{line}"
        sig = signals.get(key)
        if sig and sig["trade_ts"] < t <= sig["trade_ts"] + WINDOW_S:
            sig["vol60"] = round(sig.get("vol60", 0.0) + notional, 2)     # breakdown only
        note_exec("kalshi", league, list(teams), ev.get("title"), st, lm.K_MTYPE[kind], side, line, notional, t,
                  "taker side confirmed (Kalshi taker_side)")
        if notional < floor_for(league) or t > st - PRE_START_S:
            continue
        large += 1
        if sig:
            continue
        pf = after_fee(p)
        signals[key] = {
            "venue": "kalshi", "fixture": fk, "league": league, "teams": list(teams), "game": ev.get("title"),
            "date": datetime.fromtimestamp(st, lm.ET).date().isoformat(), "start_utc": iso(st),
            "market": lm.K_MTYPE[kind], "side": side, "line": line, "ticker": mk.get("ticker"), "taker": taker,
            "taker_flag": "taker side confirmed (Kalshi taker_side)", "price_raw": round(p, 4), "price_after_fee": pf,
            "american_after_fee": american(pf), "notional": round(notional, 2), "contracts": n,
            "rung": rung(notional, league), "trade_utc": x.get("created_time"), "trade_ts": t,
            "first_seen_utc": iso(now_s), "vol60": 0.0, "depth": None, "result": None, "units": None,
            "recovered": False}
        new += 1
    return new, large


def grade(signals, now_s):
    """Settle from Kalshi's own market result for the traded contract: flat 1.00u at the after-fee price."""
    done = 0
    for sig in signals.values():
        if sig.get("result") or (ts(sig["start_utc"]) or now_s) > now_s - 3 * 3600:
            continue
        if sig.get("venue") == "novig":
            try:
                r = lm.novig_result({"market_id": sig["market_id"], "outcome_id": sig["outcome_id"]})
            except Exception:
                continue
            if r not in ("W", "L", "P", "VOID"):
                continue
            sig["result"] = r
            sig["units"] = round(1 / sig["price_after_fee"] - 1, 4) if r == "W" else -1.0 if r == "L" else 0.0
            sig["settled_utc"] = iso(now_s)
            done += 1
            continue
        try:
            mk = (lm.get(f"{lm.KALSHI}/markets/{sig['ticker']}") or {}).get("market") or {}
        except Exception:
            continue
        res = (mk.get("result") or "").lower()
        if res not in ("yes", "no"):
            continue
        win = res == sig["taker"]
        sig["result"] = "W" if win else "L"
        sig["units"] = round(1 / sig["price_after_fee"] - 1, 4) if win else -1.0
        sig["settled_utc"] = iso(now_s)
        done += 1
    return done


def fix_kalshi_starts(signals):
    """One-time, Dec 21: Kalshi signals recorded before kstart() carry Kalshi's start + 3h. Move each to the real start
    and re-key it (the key holds the start), and mark any whose print was inside 60 minutes of the real start - or
    after it - as EXCLUDED: under the registered rule it was never a signal. Excluded rows stay on record (nothing is
    deleted) and every review must leave them out."""
    n = 0
    for k in [k for k, v in signals.items() if v.get("venue") == "kalshi" and not v.get("start_v2")]:
        v = signals.pop(k)
        st = ts(v.get("start_utc"))
        if st is None:
            signals[k] = v
            continue
        st -= KALSHI_OCC_OFFSET_S
        old_fk = v.get("fixture") or ""
        v["fixture"] = fixture_key(v["league"], v["teams"], st)
        v["start_utc"], v["start_v2"] = iso(st), True
        if (v.get("trade_ts") or 0) > st - PRE_START_S:
            v["excluded"] = ("print inside 60 minutes of the real start or in-play (Kalshi start-time defect, "
                             "fixed Dec 21) - not a signal under the registered rule")
        nk = k.replace(old_fk, v["fixture"], 1) if old_fk and k.startswith(old_fk) else k
        if nk in signals:
            v["excluded"] = v.get("excluded") or "duplicate after the Dec 21 start fix"
            nk = k + "|dup"
        signals[nk] = v
        n += 1
    return n


def load_exec(registry, now_s, mode=None):
    d, why = registry.read_json(EXECUTED)
    if isinstance(d, dict) and isinstance(d.get("items"), dict):
        EXEC["meta"], EXEC["items"] = dict(d.get("meta") or {}), d["items"]
    elif why != "http 404":
        raise RuntimeError(f"executed record unreadable ({why})")
    EXEC["meta"].setdefault("since", now_s)
    EXEC["meta"]["mode"] = mode
    cut = iso(now_s - 86400)
    EXEC["items"] = {k: v for k, v in EXEC["items"].items() if v.get("start_utc", "") >= cut}


def save_exec(registry, now_s):
    meta = {k: v for k, v in EXEC["meta"].items() if k != "mode"}
    return registry.put_json(EXECUTED, {"as_of": iso(now_s), "meta": meta, "items": EXEC["items"]},
                             message="executed record")


def poll():
    import registry
    now_s = lm.now_utc().timestamp()
    t0 = time.time()
    state, why = registry.read_json(STATE)
    if state is None and why == "http 404":
        state = {}
    signals, why2 = registry.read_json(SIGNALS)
    if signals is None and why2 == "http 404":
        signals = {}
    fails, why3 = registry.read_json(FAILURES)
    if fails is None:
        fails = []
    if not isinstance(state, dict) or not isinstance(signals, dict):
        raise RuntimeError(f"registry unreadable (state {why}, signals {why2})")
    load_exec(registry, now_s)
    fix_kalshi_starts(signals)
    first = "last_ts" not in state
    last = state.get("last_ts") or now_s
    failed_since = state.get("failed_since")     # a failed run leaves its window for this run to recover
    carry = state.get("carry_since")             # tapes a budget-limited run did not reach start from here
    vols = state.get("vol") or {}
    # Dec 23: per-ticker read point. One global carry_since dragged EVERY changed ticker back to the oldest unread
    # ticker's window: overnight Dec 22-23 carry stuck ~10h old, every run re-read 10h of tape, `seen` grew to 707k ids,
    # state.json reached 41 MB and its write failed on most runs (40+ failures). A ticker already read resumes from its
    # own last read; only never-read tickers still start from the global window.
    tread = state.get("tread") or {}
    seen = {k: v for k, v in (state.get("seen") or {}).items() if now_s - v < 6 * 3600}
    # Dec 24: the per-ticker read point did not bound `seen` - on a full NBA/NFL night Kalshi genuinely prints ~700k
    # trades in 6 hours, state.json reached 41 MB again and its write failed 21 runs in a row (02:16-05:37 UTC). A
    # ticker's next read starts at tread - 120 s, so only ITS trades from that point on can come back: dedupe ids are
    # now kept per ticker and only for trades at or after now - 300 s. The flat legacy `seen` is still checked, takes
    # no new ids, and drains within 6 hours.
    tseen = {t: d for t, d in (state.get("tseen") or {}).items() if isinstance(d, dict)}
    mkts = kalshi_markets(now_s)
    changed = [(lg, k, ev, mk) for lg, k, ev, mk in mkts if volume(mk) is None or volume(mk) > vols.get(mk["ticker"], 0)]
    if first:
        changed = []                               # forward only: the first poll only records volumes (no backfill)
    new = large = reads = 0
    unread = 0
    for i, (lg, kind, ev, mk) in enumerate(sorted(changed, key=lambda m: kstart(m[3]) or 9e12)):
        if i >= MAX_TICKERS or time.time() - t0 > BUDGET_S:
            unread = len(changed) - i              # their volume stays unrecorded -> re-read next run from `carry`
            break
        try:
            tr = kalshi_trades(mk["ticker"], (tread.get(mk["ticker"]) or min(last, failed_since or last, carry or last)) - 120)
            reads += 1
        except Exception as ex:
            fails.append({"run_utc": iso(now_s), "stage": f"trades {mk['ticker']}", "error": type(ex).__name__})
            unread += 1
            continue
        before = set(signals)
        tk = dict(tseen.get(mk["ticker"]) or {})
        a, b = process_trades(tr, lg, kind, ev, mk, signals, now_s, ChainMap(tk, seen))
        tseen[mk["ticker"]] = {k: v for k, v in tk.items() if v >= now_s - 300}
        if failed_since:
            for k in set(signals) - before:
                signals[k]["recovered"] = True     # "recovered after failed run" under its ORIGINAL trade time
        new += a
        large += b
        vols[mk["ticker"]] = volume(mk) or 0
        tread[mk["ticker"]] = now_s
    if first:
        for _, _, _, mk in mkts:
            vols[mk["ticker"]] = volume(mk) or 0
    try:
        nv = novig_poll(state, signals, now_s, fails, bool(failed_since))
    except Exception as ex:                        # Novig never blocks the Kalshi record; logged, retried next run
        fails.append({"run_utc": iso(now_s), "stage": "novig", "error": type(ex).__name__})
        nv = None
    alerts = depth_alerts()
    for sig in signals.values():
        if sig.get("depth") is None or now_s <= sig["trade_ts"] + WINDOW_S + 900:
            sig["depth"] = depth_state(sig, alerts)
    graded = grade(signals, now_s)
    if not state.get("forward_start"):
        # forward start = the first full ET day of polling (set on the first poll; Claude verifies the poller first)
        state["forward_start"] = (datetime.fromtimestamp(now_s, lm.ET).date() + timedelta(days=1)).isoformat()
    open_tickers = {mk["ticker"] for _, _, _, mk in mkts}
    state.update({"last_ts": now_s, "last_run_utc": iso(now_s), "vol": {k: v for k, v in vols.items() if k in open_tickers},
                  "tread": {k: v for k, v in tread.items() if k in open_tickers},
                  "seen": seen, "tseen": {k: v for k, v in tseen.items() if k in open_tickers and v},
                  "failed_since": None, "unavailable": UNAVAILABLE,
                  "carry_since": min(last, failed_since or last, carry or last) if unread else None})
    ok = registry.put_json(SIGNALS, signals, message="prints signals") and registry.put_json(STATE, state, message="prints state")
    if fails:
        registry.put_json(FAILURES, fails[-500:], message="prints failures")
    # Dec 23: the executed record is only saved with the state. Its trades are deduped by `seen` in state.json; saving
    # it after a failed state write let the next run re-read and re-add the same prints (double-counted usd/prints).
    ex_ok = save_exec(registry, now_s) if ok else False
    print(f"prints: {len(mkts)} Kalshi markets, {len(changed)} traded since last poll, {reads} tapes read, "
          f"{unread} carried to next run, {large} large prints, {new} new signals, {graded} graded; {len(signals)} signals on record; "
          f"forward start {state['forward_start']}; write {'ok' if ok else 'FAILED'}; "
          f"executed record {len(EXEC['items'])} sides, write {'ok' if ex_ok else 'FAILED'}")   # counts only
    print("prints novig: " + ("FAILED this run (logged; re-read next run)" if nv is None else
          "{} markets, {} traded since last poll, {} trade lists read, {} carried, {} large prints, {} new signals".format(*nv)))
    return 0 if ok else 1


def main():
    try:
        return poll()
    except Exception as ex:
        # never silent: log the failure and leave the window open for the next run to recover
        try:
            import registry
            now_s = lm.now_utc().timestamp()
            fails, _ = registry.read_json(FAILURES)
            fails = fails if isinstance(fails, list) else []
            fails.append({"run_utc": iso(now_s), "stage": "poll", "error": f"{type(ex).__name__}: {str(ex)[:120]}"})
            registry.put_json(FAILURES, fails[-500:], message="prints failures")
            st, _ = registry.read_json(STATE)
            if isinstance(st, dict) and st.get("last_ts") and not st.get("failed_since"):
                st["failed_since"] = st["last_ts"]
                registry.put_json(STATE, st, message="prints state (failed run)")
        except Exception:
            pass
        print(f"prints: FAILED ({type(ex).__name__}) - logged; next run recovers the window")
        return 1


if __name__ == "__main__":
    sys.exit(main())
