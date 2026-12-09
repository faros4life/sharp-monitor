"""Dec 9: the Nov 3 live-order price check reads Pinnacle's NHL moneyline (BM1 scope). Before this, every BM1 NHL ML play
was refused "bet not mapped to a Pinnacle market" (Detroit Red Wings ML, Dec 9 5:14 PM). Freshness rule unchanged."""
import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("ODDS_API_KEY", "test-not-a-key")
import executor as ex

ex._pin_events = lambda sk: ex._PIN.get(sk)   # no network in tests: the check reads what the test put in the cache

NOW = datetime(2026, 12, 9, 22, 15, tzinfo=timezone.utc)
FAILS = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def ev(markets):
    return [{"home_team": "New Jersey Devils", "away_team": "Detroit Red Wings",
             "bookmakers": [{"key": "pinnacle", "last_update": "2026-12-09T22:14:00Z", "markets": markets}]}]


H2H = {"key": "h2h", "last_update": "2026-12-09T22:14:00Z",
       "outcomes": [{"name": "Detroit Red Wings", "price": 160}, {"name": "New Jersey Devils", "price": -175}]}
TOT = {"key": "totals", "last_update": "2026-12-09T22:14:00Z",
       "outcomes": [{"name": "Over", "price": -105, "point": 6.0}, {"name": "Under", "price": -115, "point": 6.0}]}


def setp(sk, evs, age_s):
    ex._PIN[sk] = evs
    ex._PIN_AT[sk] = NOW - timedelta(seconds=age_s)


P_ML = {"sport": "NHL", "game": "Detroit Red Wings @ New Jersey Devils", "bet": "Detroit Red Wings ML +165"}
LC = {"am": 174}

# 1. NHL moneyline, fresh read -> passes, with a fair price and our gap to it
setp("icehockey_nhl", ev([H2H, TOT]), 30)
r = ex.pin_check(P_ML, LC, NOW)
check("NHL ML fresh -> ok", r["ok"] is True)
check("NHL ML fair is the Detroit side (plus money)", r["fair_am"] is not None and r["fair_am"] > 100)
check("NHL ML gap recorded and positive at +174", r["gap_pct"] is not None and r["gap_pct"] > 0)
check("NHL ML is no longer 'not mapped'", "not mapped" not in r["why"])

# 2. freshness rule unchanged for moneylines
setp("icehockey_nhl", ev([H2H, TOT]), ex.PIN_MAX_AGE_S + 60)
r = ex.pin_check(P_ML, LC, NOW)
check("NHL ML stale read -> refused", r["ok"] is False and "old" in r["why"])

# 3. Pinnacle without the moneyline -> refused (no guess)
setp("icehockey_nhl", ev([TOT]), 30)
r = ex.pin_check(P_ML, LC, NOW)
check("NHL ML missing on Pinnacle -> refused", r["ok"] is False and "no price" in r["why"])

# 4. other sports' moneylines stay unmapped (no lane trades them)
ex._PIN["basketball_nba"] = [{"home_team": "Boston Celtics", "away_team": "New York Knicks", "bookmakers": []}]
ex._PIN_AT["basketball_nba"] = NOW
r = ex.pin_check({"sport": "NBA", "game": "New York Knicks @ Boston Celtics", "bet": "New York Knicks ML +150"}, LC, NOW)
check("NBA ML still not mapped", r["ok"] is False and "not mapped" in r["why"])

# 5. totals unchanged
setp("icehockey_nhl", ev([H2H, TOT]), 30)
r = ex.pin_check({"sport": "NHL", "game": "Detroit Red Wings @ New Jersey Devils", "bet": "Over 6 (-110)"}, {"am": -105}, NOW)
check("NHL total still checked and passes", r["ok"] is True and r["pin_line"] == 6.0)

# 6. the NHL read asks for the moneyline; other sports do not (no extra credits)
src = open(ex.__file__).read()
check("NHL request includes h2h", "'h2h,spreads,totals' if sk in PIN_ML_SPORTS else 'spreads,totals'" in src)
check("only NHL is in the moneyline set", ex.PIN_ML_SPORTS == {"icehockey_nhl"})

print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAIL'}")
raise SystemExit(1 if FAILS else 0)
