#!/usr/bin/env python3
"""STANDING DEPTH ON EVERY LINE - Bets Board monitoring only (Dec 20, 2026; Peter via Muse after Denver @ Las Vegas:
Kalshi carried ~$236K resting on Under 46.5, an ALTERNATE total, which the monitor never read. "We need to fix to see
all big money. Alternate lines could be hiding significant activity.")

INFORMATION ONLY. No lane, rule, sizing, alert threshold or order is touched; no Telegram/ntfy. The existing
liquidity-monitor new-money alerts are unchanged (they still read main lines only).

What it does every run (after each liquidity-monitor run):
 1. ALL LINES. Every listed spread and total on Kalshi, Novig and ProphetX (liquidity_monitor with LIQ_ALL_LINES=1).
    Identity = fixture (normalized teams + start) + market + line + side.
 2. STANDING trigger, two conditions, labelled on every identity:
      A  this-side resting depth >= $100,000 on a single book
      B  this-side resting depth >= $250,000 combined across books
 3. THREE MONEY RECORDS, never blended:
      STANDING  resting bids now (this job)
      NEW       standing now minus this identity's 4-hour median on that book (this job's own history)
      EXECUTED  Kalshi's own 24h traded volume on the market (BOTH sides, direction unknown) - not conviction
    Resting liquidity alone is not directional conviction and is never shown as executed money.
 4. NO DOUBLE COUNTING. Lines are tracked separately; the card and the log consolidate by game + market + direction,
    with the per-line detail underneath.
 5. DISTANCE FROM PINNACLE'S MAIN LINE at first detection (line minus Pinnacle's main line for that side), from
    odds_screen.json (sharp-monitor's 5-minute Pinnacle read; no credits).
Dedupe: post on first crossing of each identity + condition, update in place after. Public log: counts only.
"""
import json
import os
import statistics as st
import sys
import time
from datetime import datetime, timedelta, timezone

os.environ["LIQ_ALL_LINES"] = "1"
os.environ.setdefault("LIQ_PRIMARY_MIN", "50000")   # Kalshi pre-filter: no single book under $50K can feed A or B
os.environ.setdefault("LIQ_DIR", os.environ.get("RUNNER_TEMP", "/tmp") + "/standing")
import liquidity_monitor as lm   # noqa: E402

COND_A = float(os.environ.get("STAND_A", "") or "100000")
COND_B = float(os.environ.get("STAND_B", "") or "250000")
LEAGUES = [x.strip().upper() for x in (os.environ.get("STAND_LEAGUES", "") or "NFL,NCAAF,NBA,NHL,NCAAB").split(",") if x.strip()]
DOC = os.environ.get("STAND_DOC", "") or "standing/standing.json"
STATE = os.environ.get("STAND_STATE", "") or "standing/state.json"
LOG = os.environ.get("STAND_LOG", "") or "standing/log.json"
ODDS_SCREEN = os.environ.get("ODDS_SCREEN", "") or "odds_screen.json"
WIN_S = 4 * 3600
STATE_V = 2
KCODE = {"NCAAB": "NCAAMB"}
PIN_MAX_AGE_S = 30 * 60


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ts(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def screen():
    """[{league, date, teams, start, pin:{s:{team:[line,price]}, t:{Over:[..],Under:[..]}}}] or [] when stale."""
    try:
        d = json.load(open(ODDS_SCREEN))
    except Exception:
        return [], "odds_screen unreadable"
    up = ts(d.get("updated_utc"))
    stale = up is None or time.time() - up > PIN_MAX_AGE_S
    out = []
    for g in d.get("games") or []:
        s0 = ts(g.get("start"))
        if not s0:
            continue
        out.append({"league": g.get("lg"), "teams": [g.get("away"), g.get("home")], "start": s0,
                    "date": datetime.fromtimestamp(s0, lm.ET).date().isoformat(),
                    "pin": None if stale else (g.get("books") or {}).get("pinnacle")})
    return out, ("stale" if stale else None)


def merge_free_pin(games, doc, now_s=None):
    """Dec 21: paid odds screen off -> take Pinnacle's main lines from pin_free.py (OddsPapi free key, $0) for every
    game whose screen entry has none. Same shape as odds_screen.json. Returns how many games got a line."""
    now_s = now_s or time.time()
    if not isinstance(doc, dict) or (ts(doc.get("updated_utc")) or 0) < now_s - 3 * 3600:
        return 0
    n = 0
    for g in doc.get("games") or []:
        s0 = ts(g.get("start"))
        pin = (g.get("books") or {}).get("pinnacle")
        if not s0 or not pin:
            continue
        e = {"league": g.get("lg"), "teams": [g.get("away"), g.get("home")], "start": s0,
             "date": datetime.fromtimestamp(s0, lm.ET).date().isoformat(), "pin": pin}
        hit = next((x for x in games if x["league"] == e["league"] and lm.same_game(e, x)), None)
        if hit is None:
            games.append(e)
            n += 1
        elif not hit.get("pin"):
            # keep the screen's team names (side names key the Board); map the free lines onto them
            s = {}
            for team, v in (pin.get("s") or {}).items():
                i = lm.team_side(team, hit["teams"], e["league"])
                if i in (0, 1):
                    s[hit["teams"][i]] = v
            hit["pin"] = dict(pin, s=s)
            n += 1
    return n


def match(r, games):
    for g in games:
        if g["league"] == r["league"] and lm.same_game(r, g):
            return g
    return None


def side_name(r, g):
    if r["market"] == "total":
        return str(r["side"])
    teams = (g or {}).get("teams") or r.get("teams") or []
    try:
        mine = (r.get("teams") or [])[r["side"]]
    except Exception:
        return None
    if g:
        i = lm.team_side(mine, teams, r["league"])
        return teams[i] if i in (0, 1) else None
    return mine


def pin_distance(market, side, line, g):
    """line minus Pinnacle's main line for the same side (spread: that team's line; total: the total), or None."""
    pin = (g or {}).get("pin") or {}
    if line is None:
        return None, None
    try:
        if market == "total":
            pl = (pin.get("t") or {}).get("Over", [None])[0]
        else:
            pl = ((pin.get("s") or {}).get(side) or [None])[0]   # side is the screen's own team name (see side_name)
    except Exception:
        pl = None
    if pl is None:
        return None, None
    return round(float(line) - float(pl), 1), float(pl)


def read_books(days, n):
    lm.LEAGUES[:] = LEAGUES
    series = [f"KX{KCODE.get(lg, lg)}{k}" for lg in LEAGUES for k in ("SPREAD", "TOTAL")]
    for s in series:
        lg = next(l for l in LEAGUES if s.startswith(f"KX{KCODE.get(l, l)}"))
        lm.K_SERIES[s] = (lg, s.split(KCODE.get(lg, lg), 1)[1])
    lm.k_series = lambda: series   # never the slow /series listing
    rows, counts = [], {}
    for book, fn in (("kalshi", lambda: lm.kalshi_rows(days)), ("novig", lambda: lm.novig_rows(days, n)),
                     ("prophetx", lambda: lm.px_rows(days, n))):
        try:
            got = [r for r in fn() if r.get("market") in ("spread", "total")]
        except Exception as ex:
            print(f"{book}: read failed ({type(ex).__name__})")
            got = []
        counts[book] = len(got)
        rows += got
    return rows, counts


def build(rows, games, state, now_s):
    """Identities from book rows: {key: identity}. Mutates state['hist'] (4h depth history per identity-book)."""
    ids = {}
    hist = state.setdefault("hist", {})
    for r in rows:
        st0 = r.get("start")
        if r.get("side") is None or not r.get("teams") or (st0 and st0 <= now_s) or r.get("depth") is None:
            continue
        g = match(r, games)
        side = side_name(r, g)
        if side is None:
            continue
        teams = g["teams"] if g else list(r["teams"])
        start = g["start"] if g else st0
        fx = "|".join(sorted(" ".join(lm.toks(t, r["league"])) for t in teams)) + "|" + (iso(start)[:13] if start else r["date"])
        line = r.get("line")
        key = f"{r['league']}|{fx}|{r['market']}|{'' if line is None else f'{float(line):g}'}|{side}"
        x = ids.setdefault(key, {"key": key, "fixture": fx, "league": r["league"], "game": f"{teams[0]} @ {teams[1]}",
                                 "start_utc": iso(start) if start else None, "market": r["market"], "side": side,
                                 "line": line, "standing": {}, "new": {}, "price": {}, "executed_24h": None, "g": g})
        dep = float(r.get("depth") or 0)   # resting $ within 3c of this side's best bid (lm.near_depth), not the whole ladder
        bk = r["book"]
        x["standing"][bk] = max(x["standing"].get(bk, 0.0), round(dep))
        if r.get("price"):
            x["price"][bk] = r["price"]
        h = [p for p in hist.get(f"{key}|{bk}", []) if p[0] >= now_s - WIN_S]
        x["new"][bk] = round(dep - st.median([p[1] for p in h])) if len(h) >= 3 else None
        if dep >= 25000 or h:   # history only where money could matter (keeps the state small)
            hist[f"{key}|{bk}"] = h + [[round(now_s), round(dep)]]
        if bk == "kalshi":
            v = (r.get("ex_stats") or {}).get("volume_24h") or (r.get("ex_stats") or {}).get("volume_24h_fp")
            if v is not None and r.get("price"):
                x["executed_24h"] = round(float(v) * float(r["price"]))
    for k in list(hist):   # forget identities not seen for 4h
        if not hist[k] or hist[k][-1][0] < now_s - WIN_S:
            hist.pop(k)
    return ids


def attach_exec(e, groups, games, now_s):
    """Put one EXECUTED record (prints/executed.json item) on its game + market + direction group, creating the group
    when there is no standing money there: executed money is a first-class record, never dropped."""
    st0 = ts(e.get("start_utc"))
    if not st0 or st0 <= now_s or e.get("market") not in ("spread", "total", "moneyline") or not e.get("teams"):
        return
    r = {"league": e["league"], "teams": e["teams"], "market": e["market"], "side": e["side"], "line": e.get("line"),
         "date": datetime.fromtimestamp(st0, lm.ET).date().isoformat()}
    g = match(r, games)
    side = side_name(r, g)
    if side is None:
        return
    teams = g["teams"] if g else list(e["teams"])
    start = g["start"] if g else st0
    fx = "|".join(sorted(" ".join(lm.toks(t, e["league"])) for t in teams)) + "|" + iso(start)[:13]
    ck = f"{e['league']}|{fx}|{e['market']}|{side.upper() if e['market'] == 'total' else side}"
    grp = groups.setdefault(ck, {"consolidated": ck, "league": e["league"], "game": f"{teams[0]} @ {teams[1]}",
                                 "start_utc": iso(start), "market": e["market"], "direction": side, "lines": []})
    grp.setdefault("executed", []).append({"venue": e["venue"], "line": e.get("line"), "usd": e["usd"],
                                           "prints": e["prints"], "last_utc": e.get("last_utc"), "flag": e.get("flag")})


def conditions(x):
    top = max(x["standing"].values(), default=0)
    tot = sum(x["standing"].values())
    out = []
    if top >= COND_A:
        out.append("A")
    if tot >= COND_B:
        out.append("B")
    return out, top, tot


def run(now_s=None, rows=None, games=None, state=None, log=None, executed=None):
    now_s = now_s or time.time()
    fired = state.setdefault("fired", {})
    ids = build(rows, games, state, now_s)
    items, new_log = [], []
    for x in ids.values():
        conds, top, tot = conditions(x)
        if not conds:
            continue
        g = x.pop("g")
        dist, pl = pin_distance(x["market"], x["side"], x["line"], g)
        x.update(conditions=conds, top_book=max(x["standing"], key=x["standing"].get), top_usd=top, combined_usd=tot,
                 consolidated=f"{x['league']}|{x['fixture']}|{x['market']}|{x['side'].upper() if x['market'] == 'total' else x['side']}")
        for c in conds:
            fk = f"{x['key']}|{c}"
            if fk not in fired:
                fired[fk] = {"first_utc": iso(now_s), "pin_distance": dist, "pin_line": pl}
                new_log.append(dict(x, condition=c, first_utc=iso(now_s), pin_distance=dist, pin_line=pl,
                                    money_type="STANDING"))
        f0 = min((fired[f"{x['key']}|{c}"] for c in conds), key=lambda v: v["first_utc"])
        x.update(first_utc=f0["first_utc"], pin_distance=f0["pin_distance"], pin_line=f0["pin_line"],
                 alternate=(None if f0["pin_distance"] is None else abs(f0["pin_distance"]) >= 1))
        items.append(x)
    groups = {}
    for x in items:
        g = groups.setdefault(x["consolidated"], {"consolidated": x["consolidated"], "league": x["league"],
                                                   "game": x["game"], "start_utc": x["start_utc"], "market": x["market"],
                                                   "direction": x["side"], "lines": []})
        g["lines"].append({k: x[k] for k in ("line", "conditions", "standing", "new", "executed_24h", "price",
                                              "top_book", "top_usd", "combined_usd", "pin_distance", "pin_line",
                                              "alternate", "first_utc")})
    for e in executed or []:
        attach_exec(e, groups, games, now_s)
    for g in groups.values():
        g["lines"].sort(key=lambda l: -l["combined_usd"])
        g["max_standing_usd"] = max((l["combined_usd"] for l in g["lines"]), default=0)
        g["executed_usd"] = round(sum(x["usd"] for x in g.get("executed") or []))
    lean = {}
    for g in groups.values():
        gm = g["consolidated"].rsplit("|", 1)[0]
        lean.setdefault(gm, {})[g["direction"]] = (g["max_standing_usd"], g["executed_usd"])
    for g in groups.values():
        d = lean[g["consolidated"].rsplit("|", 1)[0]]
        s_lean = max(d, key=lambda k: d[k][0]) if any(v[0] for v in d.values()) else None
        e_lean = max(d, key=lambda k: d[k][1]) if any(v[1] for v in d.values()) else None
        g["standing_lean"], g["executed_lean"] = s_lean, e_lean
        g["records_disagree"] = bool(s_lean and e_lean and s_lean != e_lean)
    doc = {"as_of": iso(now_s), "conditions": {"A": COND_A, "B": COND_B},
           "groups": sorted(groups.values(), key=lambda g: -g["max_standing_usd"])}
    log = (log or []) + new_log
    return doc, log, len(ids)


def main():
    n = lm.now_utc()
    today = n.astimezone(lm.ET).date()
    days = {today, today + timedelta(days=1)}
    games, why = screen()
    import registry
    pdoc, _ = registry.read_json("pin/pin_screen.json")
    nfree = merge_free_pin(games, pdoc)
    if why:
        print(f"Pinnacle reference: paid screen {why}; free OddsPapi lines on {nfree} games (others: distance unknown)")
    rows, counts = read_books(days, n)
    print("sides read (spreads+totals, all lines):", counts)
    state, _ = registry.read_json(STATE)
    log, _ = registry.read_json(LOG)
    state = state if isinstance(state, dict) else {}
    log = log if isinstance(log, list) else []
    if state.get("v") != STATE_V:   # v1 (first run, Dec 20) measured the whole ladder, not depth near the price: discard
        state, log = {"v": STATE_V}, []
    old = len(log)
    ex, why_ex = registry.read_json("prints/executed_v2.json")
    executed = list((ex or {}).get("items", {}).values()) if isinstance(ex, dict) else []
    print("executed record:", len(executed), "sides" if executed else f"(unavailable: {why_ex})")
    doc, log, n_ids = run(n.timestamp(), rows, games, state, log, executed)
    cut = (n - timedelta(days=21)).strftime("%Y-%m-%dT%H:%M:%SZ")
    log = [x for x in log if x.get("first_utc", "") >= cut]
    for fk in [k for k, v in state.get("fired", {}).items() if v.get("first_utc", "") < cut]:
        state["fired"].pop(fk)
    print(f"identities {n_ids}, triggered groups {len(doc['groups'])}, "
          f"lines over a condition {sum(len(g['lines']) for g in doc['groups'])}, first crossings {len(log) - old}")
    ok = registry.put_json(DOC, doc, message="standing depth")
    ok &= registry.put_json(STATE, state, message="standing depth state")
    ok &= registry.put_json(LOG, log, message="standing depth log")
    print("registry write:", "ok" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
