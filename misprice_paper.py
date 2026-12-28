#!/usr/bin/env python3
"""MISPRICE BOT - PAPER (Dec 24, 2026). Peter: "make mispri[c]e bot take offer and what ever is not filled will rest on novig;
if the line is not there we add or - the hook in our favor and adjust the price to alert conver[s]ion"; "if hr to tell me
to play it manual"; "size is to win 200 if - and risk 200 if +". PAPER ONLY: reads Novig's public books, places nothing,
never imports the live executor. Purpose: what the bot would REALLY have filled, before Peter decides on a live switch.

Rules (fixed before any result; forward only from FORWARD_FROM):
  signal   the MISPRICE alert Peter gets (exec_evidence.is_misprice, 4-12h lead, seen within 30 min); first per game + market
  limit    the alert's after-fee price (Novig: no fee) - never worse
  take     every Novig offer at the limit or better on the alert line, best price first; then, for what is left, the line
           a half point / a full point BETTER for us (Novig lists half-number lines only, so +1.5's hook is +2.5 and 6's is 5.5 / 6.5), at a price worsened by line_value.convert's value of that move
           (never worse than -130). A worse line is never used.
  rest     the balance as a bid at the limit on the alert line if Novig lists it, else on the nearest better line at its
           converted price. No usable line up yet = WAIT: looked for again every run while the edge holds, and bid the
           moment one is listed (Peter, 10:10 AM: "make sure it places [a] bid if the line is not there"). Every run: pulled when Pinnacle's current fair leaves under +2% (or cannot be read), put back
           when the edge returns, ends 30 min before the start.
  fills    a resting bid counts as filled only by dollars actually OFFERED at the bid price or better at a later read -
           real bids can also be hit between reads, so this understates resting fills and never invents one.
  size     to win $200 at minus prices, risk $200 at plus prices, split across legs by share of the unit
Store: private registry paper/misprice_bot.json (copy in muse_transfers/). Public log: counts only."""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import book_check as bc
import exec_evidence as ee
import line_value as lv
import liquidity_monitor as lm
import sharp_monitor as sm

FORWARD_FROM = "2026-12-24T15:30:00Z"
OUT, COPY = "paper/misprice_bot.json", "muse_transfers/misprice_bot.json"
UNIT, CAP_AM, MIN_EDGE, STOP_MIN = 200.0, -130, 0.02, 30
BOT_RISK = 250.0     # what the ALERT tells Peter: the live bot's flat risk (executor.MISPRICE_UNIT); the paper record keeps UNIT
# probability per half point, used ONLY to re-read Pinnacle's fair at our line while a bid rests (never to set a price)
STEP = {("NBA", "spread"): .0206, ("NBA", "total"): .0116, ("NCAAB", "spread"): .015, ("NCAAB", "total"): .0116,
        ("NFL", "spread"): .015, ("NFL", "total"): .0116, ("NCAAF", "spread"): .015, ("NCAAF", "total"): .0116,
        ("NHL", "total"): .05}


REFUND = "alert venue, tie refunded"     # a whole-number ALERT line (ProphetX) refunds a tie; only that end can be whole
lv.SETTLEMENT.setdefault(REFUND, "refund")


def prob(am):
    return 1 / ee._dec(am)


def risk_full(p):
    """Dollars risked for one whole unit at implied probability p (Peter's rule)."""
    return round(UNIT if p < 0.5 else UNIT * p / (1 - p), 2)


def better(mt, sd, line, d):
    return line + d if (mt == "spread" or sd == "UNDER") else line - d


def options(a):
    """[(line, max probability, "alert line" / "+0.5" / "+1")] - the alert line first; (None, ...) for a moneyline."""
    teams = lm.split_teams(a.get("game") or "")
    if not teams:
        return None, None, []
    mt, sd, ln, _ = bc.parse_bet(a["bet"], teams, a.get("sport"))
    net = a.get("price_after_fee") if a.get("price_after_fee") is not None else a.get("price")
    if not mt or sd is None or net is None:
        return None, None, []
    out = [(ln, prob(net), "alert line")]
    if mt in ("spread", "total"):
        for d, nm in ((.5, "+0.5"), (1.0, "+1")):
            nl = better(mt, sd, ln, d)
            if abs(nl - round(nl)) < 1e-9:
                continue     # Novig lists half-number lines only
            r = lv.convert(a["sport"], mt, sd, ln, net, nl, None, REFUND, 0, None, None, CAP_AM)
            mx = min(prob(r["max_am_after_fee"]), prob(CAP_AM)) if r["status"] == "ok" and r["max_am_after_fee"] is not None else 0
            # never worse than the bot's standing -130 ceiling. No reliable value for the move (most NFL): the better line is
            # still bid, at the ALERT price - better line, same price, nothing paid for the hook - so there is always a bid.
            out.append((nl, max(mx, prob(net)), nm))
    return mt, sd, out


def text_at(a, line):
    """The alert's bet text at another line, for the Novig reader."""
    if line is None:
        return a["bet"]
    if a["bet"].startswith(("Over", "Under")):
        return re.sub(r"^(Over|Under) [\d.]+", lambda m: f"{m.group(1)} {line:g}", a["bet"])
    return re.sub(r" ([+-]?\d+(?:\.\d+)?|PK) \(", f" {line:+g} (", a["bet"], count=1)


def ladder(a, line, novig):
    """[(prob, dollars)] offered to us on Novig at exactly this line, best first; None = line not listed / unreadable."""
    try:
        r = bc.check_alert(dict(a, bet=text_at(a, line)), *novig)
    except Exception:
        return None
    if r.get("status") != "ok" or not r.get("exact_line"):
        return None
    return [(float(x["price"]), float(x["dollars"])) for x in r.get("buy_levels") or []]


def take(levels, limit, left, fee=False):
    """Legs (prob, dollars, share of unit) bought at the limit or better until `left` of the unit is used. fee=True (Dec 28):
    these are TAKES, so each price counts after Novig's fee; a resting bid being hit pays none."""
    legs = []
    for p, d in sorted(levels or []):
        p = sm.novig_net(p) if fee else p
        if p > limit + 1e-3 or left <= 1e-6:
            break
        f = min(left, d / risk_full(p))
        if f * risk_full(p) >= 1:
            legs.append((p, round(f * risk_full(p), 2), f))
            left -= f
    return legs, left


def pin_edge(a, mt, sd, line, limit, screen):
    """Edge of a bid at `limit` on `line` vs Pinnacle's current no-vig fair; None when Pinnacle cannot be read."""
    step = STEP.get((a.get("sport"), mt))
    if step is None:
        return None
    for g in (screen or {}).get("games") or []:
        if f"{g.get('away')} @ {g.get('home')}" != a.get("game") or str(g.get("start"))[:10] != str(a.get("start_utc"))[:10]:
            continue
        q = ((g.get("books") or {}).get("pinnacle") or {}).get("s" if mt == "spread" else "t") or {}
        me = {"OVER": "Over", "UNDER": "Under"}.get(sd) if mt == "total" else (g["away"], g["home"])[sd]
        ot = next((k for k in q if k != me), None)
        if me not in q or ot is None:
            return None
        pl, pp, po = float(q[me][0]), prob(q[me][1]), prob(q[ot][1])
        half = ((line - pl) if (mt == "spread" or sd == "UNDER") else (pl - line)) / .5
        return (pp / (pp + po) + half * step) / limit - 1
    return None


def hard_rock(a, mt, sd, opts, screen):
    """{"line", "price"} when Hard Rock shows our line (or better) at the converted price or better, else None."""
    for g in (screen or {}).get("games") or []:
        if f"{g.get('away')} @ {g.get('home')}" == a.get("game") and str(g.get("start"))[:10] == str(a.get("start_utc"))[:10]:
            q = ((g.get("books") or {}).get("hardrockbet") or {}).get("s" if mt == "spread" else "t") or {}
            me = {"OVER": "Over", "UNDER": "Under"}.get(sd) if mt == "total" else (g["away"], g["home"])[sd]
            if mt in ("spread", "total") and me in q:
                for ln, mx, _ in opts:
                    if abs(float(q[me][0]) - ln) < 1e-9 and prob(q[me][1]) <= mx + 1e-3:
                        return {"line": float(q[me][0]), "price": int(q[me][1])}
    return None


def am(p):
    return round(-100 * p / (1 - p)) if p >= .5 else round(100 * (1 - p) / p)


def extra_lines(a, screen=None):
    """What Peter's MISPRICE alert adds: his size, the hook price, and Hard Rock when it is a manual play."""
    mt, sd, opts = options(a)
    if not opts:
        return []
    r = BOT_RISK
    out = [f"Size: risk ${r:,.0f} to win ${r * (1 / opts[0][1] - 1):,.0f}"]
    if len(opts) > 1:
        f = (lambda x: f"{x:+g}") if mt == "spread" else (lambda x: f"{x:g}")
        out.append("If that line is gone: " + ", or ".join(f"{f(l)} at {100 * m:.1f}% or lower ({am(m):+d})" for l, m in ((l, sm.novig_gross(m)) for l, m, _ in opts[1:])))
    h = hard_rock(a, mt, sd, opts, screen)
    if h:
        out.append(f"PLAY MANUAL - HARD ROCK has {h['line']:+g} ({h['price']:+d})" if mt == "spread" else
                   f"PLAY MANUAL - HARD ROCK has {h['line']:g} ({h['price']:+d})")
    return out


def open_order(a, novig, screen, now):
    mt, sd, opts = options(a)
    r = {"alert_utc": a["alert_utc"], "seen_utc": now, "game": a["game"], "bet": a["bet"], "sport": a["sport"], "start_utc": a["start_utc"],
         "alert_book": a.get("book_key"), "alert_price_after_fee": a.get("price_after_fee"), "edge_pct": a.get("edge_pct"),
         "market": mt, "side": sd, "legs": [], "left": 1.0, "rest": None, "events": [], "result": None}
    if not opts:
        return dict(r, state="not mapped (puck line or unread bet)")
    r["options"] = [[l, round(m, 4), n] for l, m, n in opts]
    listed = {}
    for ln, mx, nm in opts:
        lad = ladder(a, ln, novig)
        listed[ln] = lad
        got, r["left"] = take(lad, mx, r["left"], fee=True)
        r["legs"] += [{"how": "take", "line": ln, "hook": nm, "p": p, "dollars": d, "share": round(f, 4), "utc": now} for p, d, f in got]
        if r["left"] <= 1e-6:
            break
    r["novig_lines_listed"] = [n for l, _, n in opts if listed.get(l) is not None]
    r["hard_rock"] = hard_rock(a, mt, sd, opts, screen)
    home = next(((l, m, n) for l, m, n in opts if listed.get(l) is not None), None)
    if r["left"] > 1e-6 and home:
        nv = a.get("book_key") == "novig"          # a Novig alert is bid at the price Novig showed, as before
        top = round(prob(a["price"]) / .005) * .005 if nv and home[2] == "alert line" else sm.novig_gross(home[1]) if nv else home[1]
        r["rest"] = {"line": home[0], "p": round(int(top / .005 + 1e-6) * .005, 3),   # Novig takes half-point prices only: 52.6% goes in at 52.5%
                     "hook": home[2], "up": True}
        r["events"].append([now, "rest"])
    r["state"] = "resting" if r["rest"] else ("filled" if r["legs"] else "waiting for the line")
    return r


def work_wait(r, a, novig, screen, now_dt):
    """The line was not on Novig: look again; bid it (or its hook) when it is listed and the edge is still there."""
    now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if now_dt >= ee.ts(r["start_utc"]) - timedelta(minutes=STOP_MIN):
        r["state"] = "line never listed"
        r["events"].append([now, "expired"])
        return r
    l, m, _ = r["options"][0]
    e = pin_edge(a, r["market"], r["side"], l, m, screen)
    if e is None or e < MIN_EDGE:
        return r
    n = open_order(a, novig, screen, now)
    if n["state"] == "waiting for the line":
        return r
    n.update(seen_utc=r["seen_utc"], kind=r.get("kind"), events=r["events"] + [[now, "line listed"]] + n["events"])
    return n


def work_rest(r, a, novig, screen, now_dt):
    """One look at a resting bid: expire, pull / re-post on Pinnacle, or fill from what is offered."""
    now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    q = r["rest"]
    if now_dt >= ee.ts(r["start_utc"]) - timedelta(minutes=STOP_MIN):
        r["state"] = "filled" if r["left"] <= 1e-6 else ("part filled, rest expired" if r["legs"] else "expired unfilled")
        r["events"].append([now, "expired"])
        return
    e = pin_edge(a, r["market"], r["side"], q["line"], q["p"], screen)
    up = e is not None and e >= MIN_EDGE
    if up != q["up"]:
        r["events"].append([now, "re-posted" if up else ("pulled: Pinnacle not readable" if e is None else f"pulled: edge {100 * e:+.1f}%")])
        q["up"] = up
        return               # a bid put back now is live from the next look
    if not up:
        return
    got, r["left"] = take(ladder(a, q["line"], novig), q["p"], r["left"])
    r["legs"] += [{"how": "rest", "line": q["line"], "hook": q["hook"], "p": q["p"], "dollars": round(f * risk_full(q["p"]), 2),
                   "share": round(f, 4), "utc": now} for p, d, f in got]      # a resting bid fills at its own price
    if r["left"] <= 1e-6:
        r["state"] = "filled"
        r["events"].append([now, "filled"])


def grade(r, finals):
    teams = lm.split_teams(r["game"])
    nm = {"OVER": "Over", "UNDER": "Under"}.get(r["side"]) if r["market"] == "total" else teams[r["side"]]
    prof = 0.0
    for g in r["legs"]:
        res = finals.result_named(r["sport"], r["game"], r["start_utc"], r["market"], nm, g["line"])
        if res not in ("W", "L", "P"):
            return False
        g["result"] = res
        prof += g["dollars"] * (1 / g["p"] - 1) if res == "W" else -g["dollars"] if res == "L" else 0
    risk = sum(g["dollars"] for g in r["legs"])
    r.update(result="graded" if r["legs"] else "no fill", risk=round(risk, 2), profit=round(prof, 2))
    return True


def probe():
    """Dec 24: the real check. For every game on the screen with a Novig spread/total, a made-up alert (a) at Novig's own
    line, (b) half a point off it - a whole number Novig never lists - and (c) one point worse than it. Reads the real books, runs
    the real order logic, records nothing. Log: counts only."""
    from collections import Counter
    nowd = datetime.now(timezone.utc)
    scr = json.load(open("odds_screen.json"))
    gs = [g for g in scr["games"] if ee.ts(g["start"]) > nowd + timedelta(hours=1)]
    evs, mks = bc.novig_catalog(int(nowd.timestamp() * 1000), int(max(ee.ts(g["start"]) for g in gs).timestamp() * 1000) + 6 * 3600 * 1000)
    m = {}
    for x in mks:
        m.setdefault(x.get("eventId"), []).append(x)
    print("PROBE side names (renamed, recognised home-first, exceptions):", *ee.name_novig_sides(evs, m))
    C, n = Counter(), 0
    for g in gs:
        for key in ("s", "t"):
            q = ((g["books"].get("novig") or {}).get(key) or {})
            if not q or n >= 40:
                continue
            side = g["away"] if key == "s" else "Under"
            if side not in q or abs(q[side][1]) > 200 or abs(q[side][1]) < 100:
                continue
            n += 1
            ln, pr = float(q[side][0]), -110
            for nm, d in (("a line listed", 0), ("b line half off", -.5), ("c line a point worse", -1.0)):
                L = ln + d
                a = {"bet": f"{side} {L:+g} ({pr:+d})" if key == "s" else f"Under {L:g} ({pr:+d})", "sport": g["lg"], "game": f"{g['away']} @ {g['home']}",
                     "start_utc": g["start"], "alert_utc": nowd.strftime("%Y-%m-%dT%H:%M:%SZ"), "price": pr, "price_after_fee": pr}
                try:
                    r = open_order(a, ({e["eventId"]: e for e in evs}, m), scr, a["alert_utc"])
                    bid = "bid out" if r["rest"] else "fully taken" if r["left"] <= 1e-6 else "NO BID"
                    where = (r["rest"] or {}).get("hook") or (r["legs"][-1]["hook"] if r["legs"] else "-")
                    C[(nm, g["lg"], bid, where)] += 1
                    if bid == "NO BID" and d == 0:
                        x = bc.check_alert(dict(a), {e["eventId"]: e for e in evs}, m)
                        print("PROBE no order:", a["game"], key, "novig says", x.get("status"), "line", x.get("novig_line"), "asked", L)
                        tk = set(lm.toks(a["game"], g["lg"]))
                        near = [e.get("description") for e in evs if tk & set(lm.toks(e.get("description") or "", g["lg"]))][:4]
                        print("PROBE   novig events sharing a word:", near)
                        for e in evs:
                            if e.get("description") in near:
                                print("PROBE   ", e["description"], [k for k in e if "eam" in k or "ompet" in k][:6],
                                      [[o.get("name") for o in x.get("outcomes") or []] + [x.get("strike")] for x in m.get(e["eventId"], [])
                                       if bc.N_MKT.get((x.get("marketType") or "").upper()) in ("spread", "moneyline")][:4])
                except Exception as ex:
                    C[(nm, g["lg"], f"ERROR {type(ex).__name__}", "-")] += 1
    print(f"PROBE {n} markets")
    for k, v in sorted(C.items()):
        print("PROBE", *k, v)
    return 0


def main():
    import registry
    nowd = datetime.now(timezone.utc)
    now = nowd.strftime("%Y-%m-%dT%H:%M:%SZ")
    alerts = [x for x in (json.load(open("alerts.json")).get("alerts") or []) if isinstance(x, dict)]
    try:
        screen = json.load(open("odds_screen.json"))
    except Exception:
        screen = None
    if screen and (not ee.ts(screen.get("updated_utc")) or nowd - ee.ts(screen["updated_utc"]) > timedelta(minutes=20)):
        screen = None        # a frozen screen must read as missing, never as Pinnacle's live price
    store, why = registry.read_json(OUT)
    if not isinstance(store, dict):
        if why != "http 404":
            print(f"misprice paper bot: store unreadable ({why}) - nothing written")
            return 1
        store = {}
    O = store.setdefault("orders", {})
    by = {f"{x.get('alert_utc')}|{x.get('game')}|{x.get('bet')}": x for x in alerts}
    seen = {(r["game"], r["start_utc"][:10], r.get("kind")) for r in O.values()}
    new = []
    for k, a in sorted(by.items()):
        t, st = ee.ts(a.get("alert_utc")), ee.ts(a.get("start_utc"))
        if k in O or not t or not st or a["alert_utc"] < FORWARD_FROM or st <= nowd or (nowd - t).total_seconds() > ee.PUSH_MAX_LAG_S:
            continue
        if not ee.is_misprice(a) or ee.bucket((st - t).total_seconds() / 3600) != ee.PUSH_BUCKET:
            continue
        g = (a["game"], a["start_utc"][:10], a.get("kind"))
        if g not in seen:
            seen.add(g)
            new.append((k, a))
    rest = [(k, r) for k, r in O.items() if r.get("state") in ("resting", "waiting for the line")]
    todo = [r for r in O.values() if r.get("result") is None and nowd > ee.ts(r["start_utc"]) + timedelta(hours=3)]
    if not new and not rest and not todo:
        print("misprice paper bot: nothing to do")
        return 0
    novig = None
    if new or rest:
        last = max(ee.ts(x["start_utc"]) for x in [a for _, a in new] + [r for _, r in rest])
        evs, mks = bc.novig_catalog(int(nowd.timestamp() * 1000), int(last.timestamp() * 1000) + 6 * 3600 * 1000)
        m = {}
        for x in mks:
            m.setdefault(x.get("eventId"), []).append(x)
        ee.name_novig_sides(evs, m)
        novig = ({e["eventId"]: e for e in evs}, m)
    for k, a in new:
        O[k] = dict(open_order(a, novig, screen, now), kind=a.get("kind"))
    for k, r in rest:
        if r["state"] == "resting":
            work_rest(r, by.get(k) or r, novig, screen, nowd)
        else:
            O[k] = work_wait(r, by.get(k) or r, novig, screen, nowd)
    n = 0
    if todo:
        import finals
        n = sum(1 for r in todo if grade(r, finals))
    store.update(spec=__doc__, forward_from=FORWARD_FROM, updated_utc=now)
    ok = registry.put_json(OUT, store, message="misprice paper bot") and registry.put_json(COPY, store, message="misprice paper bot copy")
    print(f"misprice paper bot: {len(new)} new, {len(rest)} resting looked at, {n} graded; total {len(O)}, with a fill "
          f"{sum(1 for r in O.values() if r['legs'])}; write {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--probe" in sys.argv:
        sys.exit(probe())
    sys.exit(main())
