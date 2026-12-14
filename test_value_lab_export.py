#!/usr/bin/env python3
"""value_lab_export grades fills on the gate's own basis and carries no stakes by default. OFFLINE."""
import sys
from datetime import datetime
import executor as ex
import value_lab_export as V
OK, BAD = [], []
def ck(n, g, w): (OK if g == w else BAD).append(n); print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")
now = datetime(2026, 11, 29, 15, 0, tzinfo=ex.lm.ET)
def row(key, src, alert, avg, book="prophetx", line=48.5, px_line=None, basis=None, **lo):
    r = {"key": key, "source": src, "decided_utc": "2026-11-29T16:00:00Z", "alert_line": line, "fill_line": line,
         "live_px_line": px_line if px_line is not None else line, "alert_price_after_fee": alert,
         "live_order": dict({"status": "placed", "book": book, "order_id": "OID-" + key + str(alert),
                             "asked_stake": 300.0, "filled_stake": 300.0, "avg_price": avg}, **lo)}
    if basis: r["grade_basis"] = basis
    return r
g = lambda rows: {r["game"]: r for r in V.build(rows, [], now=now)}
out = g([row("NFL|TEN @ JAX|total|UNDER", "rules", -122, -120),
         row("NFL|A @ B|total|OVER", "rules", -110, -110),
         row("NFL|C @ D|total|OVER", "rules", -110, -112),
         row("dogs|NFL|E @ F|side|E", "dogs", 101, 101, line=-6.5),
         row("12k|NFL|G @ H|side|G", "12k", -105, -104, line=-3.5),
         row("NFL|I @ J|total|UNDER", "rules", -110, -111, book="kalshi")])
ck("fill at the alert after fee: at or better", out["TEN @ JAX"]["grade"], "at or better")
ck("Lane 1, ProphetX 2c worse after fee: permitted", out["A @ B"]["grade"], "permitted")
ck("Lane 1, 4c worse: DEFECT", out["C @ D"]["grade"], "DEFECT")
ck("DOGS +101 alert, +101 raw (-101 after fee): permitted", out["E @ F"]["grade"], "permitted")
ck("12K 1c worse on ProphetX: permitted under the standard 2c (Nov 29)", out["G @ H"]["grade"], "permitted")
ck("Kalshi now graded: -111 taker, zero tolerance off TOL_BOOKS -> DEFECT", out["I @ J"]["grade"], "DEFECT")
ck("lanes from the key prefix", (out["E @ F"]["lane"], out["G @ H"]["lane"], out["TEN @ JAX"]["lane"]), ("DOGS", "12K", "LANE 1"))
alert_cost = ex.american_to_prob(-118)
b = {"prophetx|232.5": {"credit": 0.03, "tol": 0.0045, "alert_cost": alert_cost}}
o2 = g([row("NBA|IND @ CHI|total|UNDER", "rules", -118, -125, line=231.5, px_line=232.5, basis=b)])["IND @ CHI"]
ck("different line WITH the stored gate basis is graded on it", o2["grade"], "at or better")
o3 = g([row("NBA|IND @ CHI|total|UNDER", "rules", -118, -125, line=231.5, px_line=232.5)])["IND @ CHI"]
ck("different line WITHOUT a basis is labelled, never guessed", o3["grade"].startswith("line differs"), True)
ck("an unfilled leg is 'no fill'", g([row("NFL|K @ L|total|OVER", "rules", -110, None, filled_stake=None, status="refused")])["K @ L"]["grade"], "no fill")
ck("Lane 1 stake 300 of a 100 unit (Dec 14) is 3.0u", out["TEN @ JAX"]["asked_units"], 3.0)
ck("12K stake 300 of a 200 unit is 1.5u", out["G @ H"]["asked_units"], 1.5)
ck("no dollar stake column exists", [c for c in V.COLS if "stake" in c], [])
ck("an older day is excluded", V.build([dict(row("NFL|X @ Y|total|UNDER", "rules", -122, -120), decided_utc="2026-11-20T16:00:00Z")], [], now=now), [])
r0 = row("NFL|TEN @ JAX|total|UNDER", "rules", -122, -120)
ck("the same order stored twice exports once", len(V.build([r0, dict(r0)], [], now=now)), 1)
ck("an invalid American price is ungraded, not a number", V.slippage(101, 99, ex), None)
ck("no account or key fields in the columns", [c for c in V.COLS if any(w in c for w in ("account", "token", "secret"))], [])

print("\nA1 - venue fee models")
P = lambda p: {"avg_price": p}
def vrow(key, alert, book, lo, line=223.5):
    r = row(key, "rules", alert, None, book=book, line=line)
    r["live_order"].update(lo); r["live_order"]["avg_price"] = lo.get("avg_price")
    return r
k1 = V.build([vrow("NBA|K1 @ K2|total|UNDER", -110, "kalshi", {"avg_price": 0.50})], [], now=now)[0]
ck("Kalshi 0.50 taker -> cost 0.5175, better than a -110 alert", (round(V.exec_cost(0.50, 0.07), 4), k1["grade"]), (0.5175, "at or better"))
k2 = V.build([vrow("NBA|K3 @ K4|total|UNDER", -110, "kalshi", {"avg_price": 0.52})], [], now=now)[0]
ck("Kalshi 0.52 taker vs -110 alert, 0 tolerance -> DEFECT", k2["grade"], "DEFECT")
pm = V.build([vrow("NBA|P1 @ P2|total|UNDER", -110, "polymarket_us", {"avg_price": 0.52, "fee_maker": True})], [], now=now)[0]
ck("Polymarket US maker rebate lowers the cost -> at or better", pm["grade"], "at or better")
ck("a recorded execution-time fee wins over the venue model", V.fee_coef({"fee_coef": 0.095}, "polymarket_us"), 0.095)
ck("no recorded fee falls back to the venue model, never to zero", V.fee_coef({}, "kalshi"), 0.07)
ck("price formats: probability, cents, American", (V.to_prob(0.495), V.to_prob(49.5), round(V.to_prob(-110), 4)), (0.495, 0.495, 0.5238))
cid = "0894fe86-35bc-4cc6-ad8b-d6196f15e410"
nrow = vrow("NCAAF|TEN @ VAN|side|VAN", 102, "novig", {"order_id": cid, "filled_stake": None, "fee_coef": 0.0}, line=13.5)
jr = {cid: {"client_id": cid, "status": "FILLED", "filled_qty": 60600, "avg_price": 0.495,
            "ledger_leg": "live_order_other|NCAAF|Tennessee @ Vanderbilt|side|Vanderbilt|13.5|102"}}
nv = V.build([nrow], [], now=now, runner=jr)[0]
ck("Novig fill joined from the runner journal: filled, not unconfirmed", nv["status"], "filled")
ck("Vanderbilt +13.5: 0.495 at a +102 alert, zero fee -> at or better", nv["grade"], "at or better")
ck("Novig with no journal record is ungraded, never 'no fill'", V.build([nrow], [], now=now, runner={})[0]["grade"], "ungraded (novig: not in the runner journal)")
jr2 = {cid: dict(jr[cid], ledger_leg="live_order_other|NCAAF|Tennessee @ Vanderbilt|side|Vanderbilt|14.5|102")}
ck("Novig at another line with no stored basis is labelled, not guessed", V.build([nrow], [], now=now, runner=jr2)[0]["grade"].startswith("line differs"), True)
src = open("executor.py").read()
ck("evaluate() records the gate basis on the take", "grade_basis={f\"{c['book']}|{c['line']}\"" in src, True)
ck("the ledger row stores it", '"grade_basis": r.get("grade_basis")' in src, True)
# --- Dec 12: 12K v2 legs reach Muse under their own lane, on the $100 unit -----------------------------------------
import value_lab_export as _v
import executor as _exx
ck("a 12K v2 NFL leg is labelled with its league and tier", _v.lane_of({"k12_v2": True, "key": "12k|NFL|g|s", "k12_tier": 2}), "12K v2 NFL T2")
ck("a 12K v2 NHL leg is labelled NHL", _v.lane_of({"k12_v2": True, "key": "12k|NHL|g|s"}), "12K v2 NHL")
ck("the retired 12K keeps its own label", _v.lane_of({"source": "12k", "key": "12k|NFL|g|s"}), "12K")
ck("12K v2 stakes are in $100 units", _v._units(104, "12K v2 NFL T1", _exx), 1.04)
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}"); sys.exit(1 if BAD else 0)
