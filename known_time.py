"""When a bet's result became KNOWN - the one rule every walk-forward test uses (Peter, Dec 16: "Use actual settlement
timestamps wherever available. Estimated game durations and three-day fallbacks do not guarantee protection against
look-ahead bias").

  1. ACTUAL settlement time when the row carries one (liquidity alerts' settled_utc - when our grader settled it;
     Novig settledTs; any `settled_utc`). That is the moment the result existed for us.
  2. Otherwise START + the LONGEST settle lag ever measured for that league, + 1 h. Measured Dec 16 on 7,483 settled
     liquidity alerts (settled_utc - start_utc): NBA max 3.3 h, NHL 3.4, NFL 4.1, MLB 4.7, NCAAB 13.9, NCAAF 24.9,
     TENNIS 74.3. The max, not a typical game length: the old 3-4.5 h game lengths were exceeded by real NCAAB, NCAAF
     and tennis settlements, which is exactly the leak this closes. An unlisted league takes the largest bound.
  3. No start time and no settlement time -> NEVER known (excluded from every prior; still graded as a later bet).
"""
from datetime import datetime, timedelta, timezone

# Each bound is the larger of the measured max and the old game-length estimate (NHL: 3.5 > measured 3.4).
MAX_LAG_H = {"NBA": 3.3, "WNBA": 3.3, "NHL": 3.5, "NFL": 4.1, "MLB": 4.7, "NCAAB": 13.9, "NCAAF": 24.9, "TENNIS": 74.3}
BUFFER_H = 1.0
NEVER = datetime.max.replace(tzinfo=timezone.utc)


def _dt(v):
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def bound_h(league):
    return MAX_LAG_H.get(str(league or "").upper(), max(MAX_LAG_H.values())) + BUFFER_H


def known_at(settled=None, start=None, league=None):
    """datetime the result was known. Actual settlement wins; else start + measured max lag + 1 h; else NEVER."""
    s = _dt(settled)
    if s is not None:
        return s
    st = _dt(start)
    if st is not None:
        return st + timedelta(hours=bound_h(league))
    return NEVER


def known_epoch(settled=None, start=None, league=None):
    k = known_at(settled, start, league)
    return float("inf") if k == NEVER else k.timestamp()
