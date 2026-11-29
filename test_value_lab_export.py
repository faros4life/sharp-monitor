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
ck("12K 1c worse with zero tolerance: DEFECT", out["G @ H"]["grade"], "DEFECT")
ck("non-ProphetX venue is ungraded, never guessed", out["I @ J"]["grade"], "ungraded (kalshi fee model not applied)")
ck("lanes from the key prefix", (out["E @ F"]["lane"], out["G @ H"]["lane"], out["TEN @ JAX"]["lane"]), ("DOGS", "12K", "LANE 1"))
alert_cost = ex.american_to_prob(-118)
b = {"prophetx|232.5": {"credit": 0.03, "tol": 0.0045, "alert_cost": alert_cost}}
o2 = g([row("NBA|IND @ CHI|total|UNDER", "rules", -118, -125, line=231.5, px_line=232.5, basis=b)])["IND @ CHI"]
ck("different line WITH the stored gate basis is graded on it", o2["grade"], "at or better")
o3 = g([row("NBA|IND @ CHI|total|UNDER", "rules", -118, -125, line=231.5, px_line=232.5)])["IND @ CHI"]
ck("different line WITHOUT a basis is labelled, never guessed", o3["grade"].startswith("line differs"), True)
ck("an unfilled leg is 'no fill'", g([row("NFL|K @ L|total|OVER", "rules", -110, None, filled_stake=None, status="refused")])["K @ L"]["grade"], "no fill")
ck("STAKES ARE BLANK BY DEFAULT", {r["asked_stake"] for r in out.values()} | {r["filled_stake"] for r in out.values()}, {""})
ck("stakes appear only when enabled", V.build([row("NFL|TEN @ JAX|total|UNDER", "rules", -122, -120)], [], now=now, stakes=True)[0]["asked_stake"], 300.0)
ck("an older day is excluded", V.build([dict(row("NFL|X @ Y|total|UNDER", "rules", -122, -120), decided_utc="2026-11-20T16:00:00Z")], [], now=now), [])
r0 = row("NFL|TEN @ JAX|total|UNDER", "rules", -122, -120)
ck("the same order stored twice exports once", len(V.build([r0, dict(r0)], [], now=now)), 1)
ck("an invalid American price is ungraded, not a number", V.slippage(101, 99, ex), None)
ck("no account or key fields in the columns", [c for c in V.COLS if any(w in c for w in ("account", "token", "secret"))], [])
src = open("executor.py").read()
ck("evaluate() records the gate basis on the take", "grade_basis={f\"{c['book']}|{c['line']}\"" in src, True)
ck("the ledger row stores it", '"grade_basis": r.get("grade_basis")' in src, True)
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}"); sys.exit(1 if BAD else 0)
