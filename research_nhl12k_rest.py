#!/usr/bin/env python3
"""Dec 15 (Peter): replay 12K v2 NHL options A and C with the PRODUCTION resting-bid rule, plus economic CLV on the
actual NHL 12K bets. Research only - places nothing.

Production rule replayed (executor.py, 12K v2 NHL, REST ONLY): on the first NHL moneyline money alert for a game, the
whole unit rests on the money side's +/-1.5 puck line at Pinnacle FAIR after fees, until 30 minutes before the start.
Sizing: risk $100 at plus money, to win $100 at minus money. A = every bid; C = only bids at fair -150 or longer.

Fill evidence: Kalshi EXECUTED trades on the same puck-line market (research/kalshi_season KXNHLSPREAD file + trade pull).
  CONSERVATIVE fill  = after the bid, a trade printed STRICTLY better than our limit for our side (the book traded
                       through us, so a resting bid at our price would have been hit first).
  OPTIMISTIC bound   = a trade printed AT or better than our limit (touch; queue position unknown).
Fees: Kalshi maker fee modelled as 0.0175 x p x (1-p) per contract (production marks it "maker_unverified"); the limit is
set so price + fee = Pinnacle fair. Grading: the Kalshi market's own settlement.
NOT SIMULATED (stated in the output): Novig fills (Novig is FIRST in production's resting order; no Novig trade history
before Dec 11), queue position, partial fills, re-pricing after a stale quote, the real Kalshi maker fee."""
import gzip
import json
import os
from datetime import datetime, timezone

import executor as ex
import k12_signal as K
import liquidity_monitor as LM
import oddsapi_hist as OH
import research_kalshi_season as KS
import research_money as RM

SPORT = "icehockey_nhl"
cl, bk = RM.r2()
bud = OH.Budget()


def snap_at(t):
    k = RM.snap_key(SPORT, t)
    if not OH.r2_has(cl, bk, k):
        ok, why = bud.ok(30)
        if not ok:
            return None
        body = OH.fetch(SPORT, datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "h2h,spreads,totals", bud)
        OH.r2_put(cl, bk, k, {"ts": body.get("timestamp"), "data": OH.compact(body.get("data"))})
    return RM.snap(cl, bk, SPORT, t)


def am(p):
    return -100 * p / (1 - p) if p >= 0.5 else 100 * (1 - p) / p


def limit_for(fair):
    lo, hi = 0.01, 0.99
    for _ in range(50):
        m = (lo + hi) / 2
        if m + 0.0175 * m * (1 - m) > fair:
            hi = m
        else:
            lo = m
    return lo


def pin_side(sn, teams, start, side_team):
    """(point, fair) of Pinnacle's puck line for side_team at this snapshot, or (None, None)."""
    x, names = RM.match_event(sn, {"teams": teams, "start": start}, "NHL")
    if not x:
        return None, None, None
    i = teams.index(side_team)
    nm = names[i]
    q = RM.quote(x, "pinnacle", "spreads", nm)
    if not q or q[0] is None or abs(q[0]) != 1.5:
        return None, None, nm
    return q[0], RM.fair(x, "spreads", nm, q[0]), nm


# Kalshi NHL puck-line markets (validation-period file)
kmk = [json.loads(l) for l in gzip.decompress(cl.get_object(
    Bucket=bk, Key="research/kalshi_season/KXNHLSPREAD_2026-10-22_2026-12-14.jsonl.gz")["Body"].read()).decode().splitlines() if l]
kgame = [json.loads(l) for l in gzip.decompress(cl.get_object(
    Bucket=bk, Key="research/kalshi_season/KXNHLGAME_2026-10-22_2026-12-14.jsonl.gz")["Body"].read()).decode().splitlines() if l]
ev_teams = {}
for m in kgame:
    t = LM.split_teams((m.get("title") or "").replace(" Winner?", "").replace("?", ""))
    if t and t[0] and t[1]:
        ev_teams[m["ev"]] = tuple(t)


def kalshi_market(teams, start, side_team, point):
    """(ticker, our_side 'yes'/'no', result) for the +/-1.5 market matching this bet."""
    fav = side_team if point < 0 else [t for t in teams if t != side_team][0]
    for m in kmk:
        et = ev_teams.get(m["ev"])
        st0 = RM.T(m.get("start"))
        if not et or st0 is None or abs(st0 - start) > 6 * 3600:
            continue
        if not (LM.team_side(teams[0], et, "NHL") is not None and LM.team_side(teams[1], et, "NHL") is not None):
            continue
        if float(m.get("strike") or 0) != 1.5:
            continue
        lab = m.get("label") or m.get("title") or ""
        if LM.team_side(lab, (fav, [t for t in teams if t != fav][0]), "NHL") != 0:
            continue
        return m["t"], ("yes" if point < 0 else "no"), m.get("result")
    return None, None, None


if os.environ.get("DBG"):
    for m in kmk[:4]:
        print("DBG kmk", m["t"], m["ev"], repr(m.get("label")), m.get("strike"), m.get("start"), repr(m.get("title")), m.get("result"))
    print("DBG ev_teams", list(ev_teams.items())[:3], "n", len(ev_teams))
rows = K.feed()
ml = sorted([x for x in rows if str(x.get("league")).upper() == "NHL" and x.get("market") == "moneyline"],
            key=lambda x: x["alerted_utc"])
taken, bids, why_none = [], [], {}
for x in ml:
    s0, at = ex.iso_t(x.get("start_utc")), ex.iso_t(x["alerted_utc"])
    if not s0 or s0 <= at or any(ex.k12_same_game(x, t) for t in taken):
        continue
    taken.append(x)
    teams = tuple(x.get("teams") or [])
    side = x.get("side")
    if len(teams) != 2 or side not in teams:
        why_none["side not one team"] = why_none.get("side not one team", 0) + 1
        continue
    tb = RM.grid_up(at.timestamp())
    point, fair, nm = pin_side(snap_at(tb), teams, s0.timestamp(), side)
    if fair is None:
        why_none["no Pinnacle +/-1.5 at the alert"] = why_none.get("no Pinnacle +/-1.5 at the alert", 0) + 1
        continue
    close_t = int((s0.timestamp() - 300) // 600 * 600)
    cp, cfair, _ = pin_side(snap_at(close_t), teams, s0.timestamp(), side)
    tk, our, kres = kalshi_market(teams, s0.timestamp(), side, point)
    b = {"t": at.timestamp(), "game": x.get("game"), "side": side, "point": point, "fair": fair,
         "am": am(fair), "close": cfair if cp == point else None, "tk": tk, "our": our, "kres": kres}
    if tk:
        lim = limit_for(fair)
        cut = s0.timestamp() - 1800
        through = touch = False
        for tr in KS.trades(tk):
            ts = RM.T(tr.get("created_time"))
            if ts is None or ts < tb or ts > cut:
                continue
            yp = KS.px(tr, "yes")
            if yp is None:
                continue
            ourp = yp if our == "yes" else 1 - yp
            if ourp < lim - 0.005:
                through = True
            if ourp <= lim + 1e-9:
                touch = True
        b.update(lim=lim, through=through, touch=touch)
        b["res"] = None if kres not in ("yes", "no") else ("W" if kres == our else "L")
    bids.append(b)


def risk(b):
    return 100.0 if b["am"] > 0 else -b["am"]


def pnl(b):
    r = risk(b)
    return r * (1 / b["fair"] - 1) if b["res"] == "W" else -r


def card(lab, bs, fillk):
    sim = [b for b in bs if b.get("tk") and b.get("res")]
    fil = sorted([b for b in sim if b.get(fillk)], key=lambda b: b["t"])
    n = len(fil)
    if not n:
        print(f"{lab}: no fills"); return
    d = [pnl(b) for b in fil]
    s = [risk(b) for b in fil]
    h = n // 2
    cum = peak = dd = 0
    for v in d:
        cum += v; peak = max(peak, cum); dd = min(dd, cum - peak)
    clv = [b["close"] / b["fair"] - 1 for b in fil if b.get("close")]
    ch = len(clv) // 2
    w = sum(b["res"] == "W" for b in fil)
    print(f"{lab:44s} fill {n}/{len(sim)} ({100 * n / max(1, len(sim)):.0f}%) | {w}-{n - w} | ${sum(d):+,.0f} on ${sum(s):,.0f} | "
          f"ROI {100 * sum(d) / sum(s):+.1f}% | halves {100 * sum(d[:h]) / sum(s[:h]):+.1f}% / {100 * sum(d[h:]) / sum(s[h:]):+.1f}% | "
          f"econ CLV {(100 * sum(clv) / len(clv)) if clv else float('nan'):+.2f}% (halves "
          f"{(100 * sum(clv[:ch]) / max(1, ch)) if ch else float('nan'):+.2f}/{(100 * sum(clv[ch:]) / max(1, len(clv) - ch)) if clv[ch:] else float('nan'):+.2f}; "
          f"{len(clv)}/{n}) | max DD ${dd:,.0f}")


print(f"first NHL ML money alerts {len(taken)}; bids priced {len(bids)}; not priced: {why_none}")
print(f"with a Kalshi +/-1.5 market and settlement: {sum(1 for b in bids if b.get('tk') and b.get('res'))}; "
      f"no Kalshi market matched: {sum(1 for b in bids if not b.get('tk'))}")
for fk, lab in (("through", "CONSERVATIVE (traded through)"), ("touch", "OPTIMISTIC (touched)")):
    print(f"\n== {lab}")
    card("A every bid", bids, fk)
    card("C bids at fair -150 or longer", [b for b in bids if b["am"] >= -150], fk)
    card("  (excluded by C: fair worse than -150)", [b for b in bids if b["am"] < -150], fk)

# Economic CLV on the actual NHL 12K bets (passed in as date|team|line|price; no stakes)
act = [a.split("|") for a in (os.environ.get("ACTUAL") or "").split(";") if a]
print("\n== ACTUAL NHL 12K BETS: econ CLV vs Pinnacle's same-line no-vig close")
vals = []
for d, team, line, price in act:
    line, price = float(line), float(price)
    g = [x for x in ml if any(LM.team_side(team, (t, "zzz"), "NHL") == 0 for t in (x.get("teams") or []))
         and str(x.get("start_utc"))[:10] in (d, (datetime.fromisoformat(d) .replace(tzinfo=timezone.utc).date()).isoformat())]
    g = g or [x for x in ml if any(LM.team_side(team, (t, "zzz"), "NHL") == 0 for t in (x.get("teams") or []))
              and abs((ex.iso_t(x["start_utc"]).date() - datetime.fromisoformat(d).date()).days) <= 1]
    if not g:
        print(f"  {d} {team} {line:+g} {price:+g}: game not found - CLV unknown"); continue
    x = g[0]
    if os.environ.get("DBG"):
        print("DBG actual", team, d, "->", x.get("game"), x.get("teams"), x.get("start_utc"))
    s0 = ex.iso_t(x["start_utc"]).timestamp()
    sn = snap_at(int((s0 - 300) // 600 * 600))
    xx, names = RM.match_event(sn, {"teams": tuple(x["teams"]), "start": s0}, "NHL")
    if not xx:
        print(f"  {d} {team}: no Pinnacle close - CLV unknown"); continue
    nm = [n for n in names.values() if LM.team_side(team, (n, "zzz"), "NHL") == 0]
    mk, pt = ("h2h", None) if line == 0 else ("spreads", line)
    f = RM.fair(xx, mk, nm[0], pt) if nm else None
    dec = 1 + (price / 100 if price > 0 else 100 / -price)
    if f is None:
        print(f"  {d} {team} {line:+g} {price:+g}: Pinnacle close not at this line - CLV unknown"); continue
    c = dec * f - 1
    vals.append(c)
    print(f"  {d} {team} {line:+g} at {price:+g}: Pinnacle close fair {am(f):+.0f} -> econ CLV {100 * c:+.2f}%")
if vals:
    print(f"  ACTUAL: econ CLV mean {100 * sum(vals) / len(vals):+.2f}% on {len(vals)}/{len(act)} bets; positive {sum(v > 0 for v in vals)}")
print(f"\ncredits this run {bud.spent}; account remaining {bud.remaining}")
print("NOT SIMULATED: Novig fills (production rests on Novig FIRST; Novig trade history starts Dec 11), queue position,"
      " partial fills, re-pricing after a stale quote, the exact Kalshi maker fee (modelled 0.0175 p(1-p)).")
