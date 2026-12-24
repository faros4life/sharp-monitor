"""Dec 24: -100 is +100; alert and book are both compared after fees (Pacers/Suns, Raptors, Oklahoma were misread as $0)."""
import os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import exec_evidence as e
f = 0
def ok(n, c):
    global f
    f += not c; print(("ok   " if c else "FAIL ") + n)
ok("even money", e.at_or_better(-100, 100) and e.at_or_better(100, -100))
ok("worse is worse", not e.at_or_better(-117, -113) and not e.at_or_better(-142, -126) and not e.at_or_better(-113, -111))
ok("better is better", e.at_or_better(-106, -108) and e.at_or_better(105, -105))
b = e.fix_dollars({"novig": {"status": "ok", "buy_levels": [{"american": -100, "dollars": 500}, {"american": -110, "dollars": 900}],
    "dollars_at_alert_price_or_better": 0}, "prophetx": {"status": "ok", "buy_levels": [{"american": 102, "american_after_fee": 100, "dollars": 70}]}}, 100)
ok("ladder recounted", b["novig"]["dollars_at_alert_price_or_better"] == 500 and b["prophetx"]["dollars_at_alert_price_or_better"] == 70)
r = {"alert_price": -123, "alert_price_after_fee": -126, "pricing_venue": "prophetx",
     "pricing_venue_reading": {"status": "ok", "exact_line": True, "best_price_american": -126, "dollars_at_best": 91, "dollars_at_alert_price_or_better": 0},
     "venues": {"prophetx": {"status": "ok", "exact_line": True, "best_price_american": -126, "dollars_at_best": 91, "dollars_at_alert_price_or_better": 0}}}
ok("old record corrected once", e.correct_old(r) and r["gettable_at_alert_price_on_pricing_venue"] and r["dollars_at_alert_price_all_exact_venues"] == 91 and not e.correct_old(r))
sys.exit(1 if f else 0)
