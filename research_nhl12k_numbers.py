#!/usr/bin/env python3
"""Dec 15 (Peter: "show all three options using actual production sizing, halves, economic CLV, max drawdown,
realistic executable prices"). 12K v2 NHL replay, Oct 22-Dec 14: first NHL ML money alert per game -> the money
side's puck line, graded by the feed's own result. Research only. Counts/units/dollars in the log are REPLAY
dollars at production sizing (risk $100 at plus money, to win $100 at minus money), not account balances.
Economic CLV: executable after-fee entry vs Pinnacle no-vig at the SAME puck line in the last snapshot before start
(Odds API, cached in R2 research/oddsapi/snap10/, 10 credits per start-time)."""
import os
import k12_signal as K
import executor as ex
import research_money as RM

def dec(a):
    a = float(a)
    return 1 + (a / 100 if a > 0 else 100 / -a)

def am(p):          # implied prob -> american
    return -100 * p / (1 - p) if p >= 0.5 else 100 * (1 - p) / p

rows = K.feed()
ml = [x for x in rows if str(x.get("league")).upper() == "NHL" and x.get("market") == "moneyline" and x.get("price_american") is not None]
sp = [x for x in rows if str(x.get("league")).upper() == "NHL" and x.get("market") == "spread" and x.get("price_american") is not None
      and x.get("result") in ("W", "L", "P")]
taken, plays = [], []
for x in sorted(ml, key=lambda x: x["alerted_utc"]):
    s0, at = ex.iso_t(x.get("start_utc")), ex.iso_t(x["alerted_utc"])
    if not s0 or s0 <= at or any(ex.k12_same_game(x, t) for t in taken):
        continue
    taken.append(x)
    s = [y for y in sp if y.get("side") == x.get("side") and set(y.get("teams") or []) == set(x.get("teams") or [])
         and ex.iso_t(y.get("start_utc")) == s0 and abs(float(y.get("line") or 0)) == 1.5]   # production bets the +/-1.5 puck line only
    if s:
        y = min(s, key=lambda y: abs((ex.iso_t(y["alerted_utc"]) - at).total_seconds()))
        plays.append((x, y))

cl = bk = None
if os.environ.get("R2_ENDPOINT"):
    import oddsapi_hist as OH
    cl, bk = RM.r2()
    bud = OH.Budget()

def pin_close(y):
    """Pinnacle no-vig prob for this side at this puck line, last snapshot before start."""
    if not cl:
        return None
    st0 = ex.iso_t(y["start_utc"])
    t = int((st0.timestamp() - 300) // 600 * 600)
    k = RM.snap_key("icehockey_nhl", t)
    if not OH.r2_has(cl, bk, k):
        ok, why = bud.ok(30)
        if not ok:
            return None
        from datetime import datetime, timezone
        body = OH.fetch("icehockey_nhl", datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "h2h,spreads,totals", bud)
        OH.r2_put(cl, bk, k, {"ts": body.get("timestamp"), "data": OH.compact(body.get("data"))})
    sn = RM.snap(cl, bk, "icehockey_nhl", t)
    teams = tuple(y.get("teams") or [])
    if len(teams) != 2:
        return None
    e = {"teams": teams, "start": st0.timestamp()}
    xx, names = RM.match_event(sn, e, "NHL")
    if not xx:
        return None
    side = y.get("side")
    i = teams.index(side) if side in teams else None          # feed side is the team NAME (reader fix)
    nm = names.get(i) if i is not None else None
    line = y.get("line")
    if nm is None or line is None:
        return None
    return RM.fair(xx, "spreads", nm, float(line))

out = []
for x, y in plays:
    p_alert = float(y["price_american"])
    p15 = y.get("price_after_15m")
    p15a = am(float(p15)) if p15 not in (None, 0) and 0 < float(p15) < 1 else None
    fair = pin_close(y)
    out.append({"t": y["alerted_utc"], "game": y.get("game"), "res": y["result"], "p": p_alert, "p15": p15a, "fair": fair})

def stake(p):            # production sizing: risk $100 at plus money, to win $100 at minus money
    return 100.0 if p > 0 else -p

def pnl(r, p):
    if r["res"] == "P":
        return 0.0
    s = stake(p)
    return s * (dec(p) - 1) if r["res"] == "W" else -s

def card(lab, rs, pk):
    rs = [r for r in rs if r.get(pk) is not None]
    rs.sort(key=lambda r: r["t"])
    n = len(rs)
    if not n:
        print(f"{lab}: n 0"); return
    d = [pnl(r, r[pk]) for r in rs]
    s = [stake(r[pk]) for r in rs]
    h = n // 2
    cum = peak = dd = 0
    for v in d:
        cum += v; peak = max(peak, cum); dd = min(dd, cum - peak)
    clv = [dec(r[pk]) * r["fair"] - 1 for r in rs if r.get("fair")]
    ch = len(clv) // 2
    w = sum(r["res"] == "W" for r in rs); l = sum(r["res"] == "L" for r in rs)
    print(f"{lab:38s} {w}-{l} | ${sum(d):+,.0f} on ${sum(s):,.0f} | ROI {100*sum(d)/sum(s):+.1f}% | halves "
          f"{100*sum(d[:h])/sum(s[:h]):+.1f}% / {100*sum(d[h:])/sum(s[h:]):+.1f}% | econ CLV "
          f"{(100*sum(clv)/len(clv)) if clv else float('nan'):+.2f}% (halves {(100*sum(clv[:ch])/max(1,ch)) if ch else float('nan'):+.2f}/"
          f"{(100*sum(clv[ch:])/max(1,len(clv)-ch)) if clv[ch:] else float('nan'):+.2f}, {len(clv)}/{n} with Pinnacle close) | max DD ${dd:,.0f} | n {n}")

print(f"plays {len(out)}; price exactly -100: {sum(1 for r in out if r['p'] == -100)} (the 2 that fell between the -101 and +100 bands)")
for pk, lab in (("p", "AT THE ALERT PRICE (executable then)"), ("p15", "15 MIN LATER PRICE (realistic delay)")):
    print(f"\n== {lab}")
    card("A keep all", out, pk)
    card("B skip -200 or worse", [r for r in out if r[pk] is None or r[pk] > -200], pk)
    card("C cap at -150", [r for r in out if r[pk] is None or r[pk] >= -150], pk)
    for nm, f in (("+100 or more", lambda p: p >= 100), ("-100 (even)", lambda p: -100.5 <= p < 100), ("-101..-150", lambda p: -150 <= p < -100.5),
                  ("-151..-199", lambda p: -200 < p < -150), ("-200..-249", lambda p: -250 < p <= -200), ("-250 or worse", lambda p: p <= -250)):
        card("   band " + nm, [r for r in out if r.get(pk) is not None and f(r[pk])], pk)
if cl:
    print(f"\ncredits this run {bud.spent}; account remaining {bud.remaining}")
