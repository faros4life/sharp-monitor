"""Dec 15: NHL puck-line fill tracker is reporting-only and keeps puck lines apart from moneylines."""
src = open("k12_nhl_pl_track.py").read()
fails = 0
def ok(n, c):
    global fails
    print(("  PASS " if c else "  FAIL ") + n); fails += (not c)
ok("reporting only: no order/cancel/stake calls", not any(w in src for w in ("place_order", "cancel_order", "live_stake(", "rest_bid(", "novig_submit", "kalshi_order")))
ok("puck line (+/-1.5) and moneyline kept separate", 'kind = "PL" if abs(line) == 1.5 else ("ML" if line == 0' in src)
ok("adverse = filled after fair moved against us by > 1pp", 'f_fill < f_place - 0.01' in src)
ok("review notes at 20 and 30 settled, each once", "(20, 30)" in src and "reviews_sent" in src)
ok("writes the private registry (health/k12_nhl_pl.json), never a repo file", 'registry.put_json(OUT' in src and 'open(' not in src)
print(f"{5 - fails} passed, {fails} failed")
raise SystemExit(1 if fails else 0)
