"""Dec 22: forward execution evidence - series selection, governing first signal per game, lead buckets, gettable flag,
Polymarket Global never counted, grading copied from the feed. No network."""
import os, sys
from datetime import datetime, timedelta, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT); os.chdir(ROOT)
import exec_evidence as ee
P = F = 0
def ok(n, c):
    global P, F
    if c: P += 1
    else: F += 1; print("FAIL", n)
now = datetime(2026, 12, 22, 22, tzinfo=timezone.utc)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
A = [{"alert_utc": iso(now - timedelta(minutes=5)), "start_utc": iso(now + timedelta(hours=3)), "sport": "NCAAB",
      "game": "Mercer Bears @ Tennessee Tech Golden Eagles", "bet": "Mercer Bears +13.5 (-110)", "book_key": "kalshi", "price": -110},
     {"alert_utc": iso(now - timedelta(minutes=2)), "start_utc": iso(now + timedelta(hours=3)), "sport": "NCAAB",
      "game": "Mercer Bears @ Tennessee Tech Golden Eagles", "bet": "Tennessee Tech Golden Eagles +2.5 (-110)", "book_key": "kalshi"},
     {"alert_utc": iso(now - timedelta(minutes=1)), "start_utc": iso(now + timedelta(hours=13)), "sport": "NBA",
      "game": "A @ B", "bet": "Under 220.5 (-105)", "book_key": "novig", "sent_to_phone": True, "edge_pct": 2.4},
     {"alert_utc": iso(now - timedelta(minutes=1)), "start_utc": iso(now + timedelta(hours=13)), "sport": "NBA",
      "game": "C @ D", "bet": "Under 220.5 (-105)", "book_key": "hardrockbet_fl", "sent_to_phone": True, "edge_pct": 5},
     {"alert_utc": iso(now - timedelta(hours=5)), "start_utc": iso(now + timedelta(hours=3)), "sport": "NCAAB",
      "game": "E @ F", "bet": "E +4.5 (-110)", "book_key": "kalshi"}]
sel = ee.select(A, now, {})
ok("selection", [(s, a["bet"][:8], g) for s, a, g, k in sel] == [("CBB KALSHI UNDERDOGS", "Mercer B", True),
   ("CBB KALSHI UNDERDOGS", "Tennesse", False), ("EXCHANGE MISPRICE", "Under 22", True)])
ok("buckets", [ee.bucket(x) for x in (1, 4, 13, 30)] == ["0-4h", "4-12h", "12-24h", "24h+"])
books = {"kalshi": {"status": "ok", "best_price_american": -108, "dollars_at_alert_price_or_better": 1200, "exact_line": True},
         "polymarket": {"status": "ok", "best_price_american": -102, "dollars_at_alert_price_or_better": 99999, "exact_line": True}}
r = ee.record("CBB KALSHI UNDERDOGS", A[0], True, now, books)
ok("record", r["lead_bucket"] == "0-4h" and r["lag_s"] == 300 and r["gettable_at_alert_price_on_pricing_venue"] is True)
ok("global Polymarket never counted", r["dollars_at_alert_price_all_exact_venues"] == 1200)
store = {"k": r}
ok("store dedupe", ee.select(A[:1], now, {ee.select(A[:1], now, {})[0][3]: r}) == [])
A[0]["result"] = "W"
ok("graded from feed", ee.grade(store, A) == 1 and r["result"] == "W")
L = {"alert_utc": "2026-12-22T05:22:08Z", "start_utc": "2026-12-23T00:00:00Z", "sport": "NBA", "game": "Toronto Raptors @ Washington Wizards",
     "bet": "Washington Wizards +1.5 (-113)", "book_key": "prophetx", "sent_to_phone": True, "edge_pct": 7.4}
X = dict(L, alert_utc="2026-12-22T05:22:09Z")
ls = ee.select([L, X], now, {})
ok("late capture: named signal only, past lookback", [a["alert_utc"] for _, a, _, _ in ls] == [L["alert_utc"]])
lr = ee.record("EXCHANGE MISPRICE", L, True, now, {})
ok("late capture flagged, 12-24h, never pushable", lr.get("late_captured") is True and lr["lead_bucket"] == "12-24h"
   and lr["lag_s"] > ee.PUSH_MAX_LAG_S and "late_captured" not in r)
src = open("exec_evidence.py").read()
ok("no paid data / no orders", "hr_check" not in src and "ODDS_API" not in src and "_place(" not in src and "order(" not in src)

# 4-12h push only, message content
m = dict(ee.record("EXCHANGE MISPRICE", A[2], True, now, {"novig": {"status": "ok", "best_price_american": -104,
         "dollars_at_alert_price_or_better": 2500, "exact_line": True}}), alert_price=-105, alert_price_after_fee=-105)
ok("misprice record bucket", m["lead_bucket"] == "12-24h")
m2 = dict(m, lead_bucket="4-12h", lead_h=6.0)
t = ee.push_text(m2)
ok("alert text", t.startswith("MISPRICE (4-12h) - PAPER") and "Bet: Under 220.5 on Novig" in t and "Money at that price: $2,500" in t
   and "51.2% or lower (-105 or better" in t and "edge +2.4%" in t and "Pinnacle fair: 52.4%" in t)
calls = []
ee.push = lambda r: calls.append(r["lead_bucket"]) or (True, True)
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
