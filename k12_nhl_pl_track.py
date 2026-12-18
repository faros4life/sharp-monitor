#!/usr/bin/env python3
"""12K v2 NHL PUCK-LINE FILL TRACKER (Peter, Dec 15 1:31 PM: "Track actual NHL 12K puck-line fills separately from
moneylines. Record Pinnacle fair at order placement, at fill and at close. Determine whether resting bids are being
filled after fair value moves against us. Review at 20 and 30 settled puck-line bets").

Reporting only - nothing here can place, size or cancel an order.
Per actual 12K v2 NHL resting leg on a +/-1.5 puck line (health/k12v2_orders.json, written by k12v2_pnl.py):
  fair_place  Pinnacle no-vig for our side at the same line, Odds API snapshot at the order's decision time
  fair_fill   the same at the time the fill was RECORDED (registry fills ts - the fill watcher's read time, minutes
              after the venue match; Novig gives no per-match timestamp here)
  fair_close  the same in the last snapshot before the start
  adverse     filled AND fair_fill < fair_place - 1pp  (we were filled after fair moved against us)
  econ CLV    entry (the order's after-fee limit) vs fair_close
Moneyline legs are tracked apart (kind "ML"), never mixed into the puck-line numbers.
Writes the private registry health/k12_nhl_pl.json; the log prints counts only. Sends ONE Telegram note when the
settled puck-line count first reaches 20 and again at 30 (the review points)."""
import os
import re
import sys
from datetime import datetime, timezone

import executor as ex
import oddsapi_hist as OH
import registry
import research_money as RM

SPORT, OUT, REVIEW = "icehockey_nhl", "health/k12_nhl_pl.json", (20, 30)


def am(p):
    return -100 * p / (1 - p) if p >= 0.5 else 100 * (1 - p) / p


def main():
    cl, bk = RM.r2()
    bud = OH.Budget()
    bud.cap = int(os.environ.get("OH_RUN_CAP", "3000"))
    st, why = registry.read_json("health/k12v2_orders.json")
    if st is None:
        print(f"NHL PL TRACK: orders state unreadable ({why}) - nothing written")
        return 1
    reg = registry.load() or {}
    rows = {str((r.get("live_rest") or {}).get("order_id")): r for r in reg.get("orders") or [] if r.get("live_rest")}
    import book_live
    nv = {str(x.get("client_id")): x for x in (book_live.novig_results() or [])}   # home runner's Novig order results
    prev, _ = registry.read_json(OUT)
    prev = prev or {}
    snaps = {}

    def fair_at(t, teams, start, side, line):
        if t is None:
            return None
        g = int(t // 600 * 600)
        if g not in snaps:
            k = RM.snap_key(SPORT, g)
            if not OH.r2_has(cl, bk, k):
                ok, _w = bud.ok(30)
                if not ok:
                    return None
                body = OH.fetch(SPORT, datetime.fromtimestamp(g, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "h2h,spreads,totals", bud)
                OH.r2_put(cl, bk, k, {"ts": body.get("timestamp"), "data": OH.compact(body.get("data"))})
            snaps[g] = RM.snap(cl, bk, SPORT, g)
        x, names = RM.match_event(snaps[g], {"teams": teams, "start": start}, "NHL")
        if not x:
            return None
        i = teams.index(side) if side in teams else None
        if i is None:
            return None
        return RM.fair(x, "spreads" if line else "h2h", names[i], line if line else None)

    out = []
    for oid, leg in (st.get("legs") or {}).items():
        if str(leg.get("league")).upper() != "NHL":
            continue
        m = re.match(r"^(?P<side>.+?) (?P<line>[+-]\d+(?:\.\d+)?) \((?P<am>[+-]\d+)\)$", str(leg.get("bet") or ""))
        key = str(leg.get("key") or "")
        parts = [p for p in key.split("|") if p]
        if not m or len(parts) < 4:
            continue
        line = float(m.group("line"))
        kind = "PL" if abs(line) == 1.5 else ("ML" if line == 0 else "OTHER")
        teams = tuple(t.strip() for t in re.split(r" @ | vs\.? | at ", parts[1]))
        side = parts[3]
        start = ex.iso_t(leg.get("start_utc"))
        row = rows.get(oid) or {}
        lr = row.get("live_rest") or {}
        fl = nv.get(oid) or {}
        placed = ex.iso_t(row.get("decided_utc") or fl.get("placed_utc"))
        # Novig: the runner's last update on a FILLED/PARTIAL order = when the fill was read (minutes after the match).
        # Kalshi rests: no fill time here -> fair at fill stays unknown (never guessed).
        filled_ts = ex.iso_t(fl.get("updated_utc")) if str(fl.get("status") or "").upper() in ("FILLED", "PARTIAL", "PARTIALLY_FILLED") else None
        did_fill = bool(leg.get("filled")) and float(leg.get("filled") or 0) > 0
        s0 = start.timestamp() if start else None
        f_place = fair_at(placed.timestamp() if placed else None, teams, s0, side, line)
        f_fill = fair_at(filled_ts.timestamp() if filled_ts else None, teams, s0, side, line) if did_fill else None
        f_close = fair_at(s0 - 300, teams, s0, side, line) if s0 and datetime.now(timezone.utc).timestamp() > s0 else None
        entry = 1 + (int(m.group("am")) / 100 if int(m.group("am")) > 0 else 100 / -int(m.group("am")))
        out.append({"oid": oid, "kind": kind, "bet": leg.get("bet"), "game": parts[1], "start_utc": leg.get("start_utc"),
                    "placed_utc": row.get("decided_utc"), "fill_seen_utc": fl.get("updated_utc") if filled_ts else None,
                    "filled": did_fill, "result": leg.get("result"),
                    "fair_place": f_place, "fair_fill": f_fill, "fair_close": f_close,
                    "fair_place_am": round(am(f_place)) if f_place else None,
                    "fair_fill_am": round(am(f_fill)) if f_fill else None,
                    "fair_close_am": round(am(f_close)) if f_close else None,
                    "adverse": (f_fill is not None and f_place is not None and f_fill < f_place - 0.01),
                    "econ_clv": (entry * f_close - 1) if (f_close and did_fill) else None})
    pl = [r for r in out if r["kind"] == "PL" and r["filled"]]
    settled = [r for r in pl if r["result"] in ("W", "L", "P")]
    adv = [r for r in pl if r["adverse"]]
    known = [r for r in pl if r["fair_fill"] is not None and r["fair_place"] is not None]
    clv = [r["econ_clv"] for r in pl if r["econ_clv"] is not None]
    summ = {"puckline_filled": len(pl), "puckline_settled": len(settled),
            "puckline_W": sum(r["result"] == "W" for r in settled), "puckline_L": sum(r["result"] == "L" for r in settled),
            "adverse_fills": len(adv), "fill_fair_known": len(known),
            "avg_fair_move_place_to_fill_pp": round(100 * sum(r["fair_fill"] - r["fair_place"] for r in known) / len(known), 2) if known else None,
            "econ_clv_avg_pct": round(100 * sum(clv) / len(clv), 2) if clv else None, "econ_clv_n": len(clv),
            "moneyline_legs": sum(1 for r in out if r["kind"] == "ML"),
            "reviews_sent": prev.get("reviews_sent") or []}
    for n in REVIEW:
        if summ["puckline_settled"] >= n and n not in summ["reviews_sent"]:
            if getattr(ex, "K12_NHL_PAPER", True):
                # Dec 18 (Peter: "nhl is off no more telegram"; standing rule: no notifications for paused or paper-only
                # strategies). 12K NHL is paper only, so the review is logged and marked done - never sent.
                print(f"12K NHL puck-line review due at {n} settled - logged only (NHL is paper only, no notification)")
                summ["reviews_sent"] = summ["reviews_sent"] + [n]
                continue
            try:
                ex.tg(f"12K NHL PUCK-LINE REVIEW DUE: {summ['puckline_settled']} settled puck-line bets "
                      f"({summ['puckline_W']}-{summ['puckline_L']}). Filled after fair moved against us: "
                      f"{summ['adverse_fills']} of {summ['fill_fair_known']}. Econ CLV {summ['econ_clv_avg_pct']}% "
                      f"on {summ['econ_clv_n']}. Ask Claude for the full review.")
                summ["reviews_sent"] = summ["reviews_sent"] + [n]
            except Exception as e:
                print(f"review note not sent ({type(e).__name__})")
    registry.put_json(OUT, {"summary": summ, "legs": out, "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
                      "12K NHL puck-line fill tracker")
    print(f"NHL PL TRACK: puck-line filled {summ['puckline_filled']}, settled {summ['puckline_settled']} "
          f"({summ['puckline_W']}-{summ['puckline_L']}), adverse fills {summ['adverse_fills']} of {summ['fill_fair_known']} "
          f"with fair known, ML legs {summ['moneyline_legs']} (separate); credits {bud.spent}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
