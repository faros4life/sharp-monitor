#!/usr/bin/env python3
"""A FINISHED GAME NEVER BLOCKS A NEW PLAY (Dec 30, 2026). Peter: "When a game is over it should not block any new play on any
trigger."

A hand-logged bet names two teams and no date, so for its whole 5-day window it blocked the NEXT game between them too - and a
note re-sent later started those 5 days again (Dec 30: seven finished games, one of them "holding" that night's rematch).
over(note) is True only when ESPN shows a COMPLETED game between those two teams that started after the bet was placed (4 hours'
grace for a bet made in play), within the bet's own horizon: 9 days for football, 4 for the rest.
Dec 30, 9:34 AM (Peter: "If the start game time was the day before just clean them out"): a game that STARTED on an earlier ET
day is over too, whether or not a final was read. Names are tried in full first, then by nickname when both teams match.
Anything else - no time on the note, no sport, teams not matched, scores not readable, game still on - is False: the bet keeps
blocking, exactly as before. Free scores only; nothing here places or prices a bet."""
import re
from datetime import datetime, timedelta, timezone

import sharp_monitor as sm

GRACE, FOOTBALL, OTHER = timedelta(hours=4), 9, 4


def _t(x):
    try:
        t = datetime.fromisoformat(str(x).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:                       # no zone = ET; a bare date = noon ET
        t = t.replace(hour=12 if len(str(x).strip()) <= 10 else t.hour, tzinfo=sm.ET)
    return t


def placed(n):
    """When the bet was made: the note's own time, or its email's when that is earlier or the only one."""
    ts = [t for t in (_t(n.get("placed")), _t(n.get("_sent"))) if t]
    return min(ts) if ts else None


def _days(n, now):
    t = placed(n)
    if not t:
        return []
    d0, last = (t - GRACE).astimezone(sm.ET).date(), now.astimezone(sm.ET).date()
    k = FOOTBALL if str(n.get("sport") or "").upper() in ("NFL", "NCAAF") else OTHER
    return [(d0 + timedelta(days=i)).isoformat() for i in range(k + 1) if d0 + timedelta(days=i) <= last]


def over(n, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        lg, t = str(n.get("sport") or "").upper(), placed(n)
        two = re.split(r"\s+(?:@|vs\.?|at)\s+", str(n.get("game") or "").strip())
        if lg not in sm.ESPN_PATH or not t or len(two) != 2 or "parlay" in str(n.get("game")).lower():
            return False
        for day in _days(n, now):
            for extra in [None] + sm.ESPN_MORE.get(lg, []):
                for g in sm.espn_scoreboard(lg, day, extra):
                    st = _t(g.get("start"))
                    if not st or st < t - GRACE:
                        continue
                    if not g.get("done") and st.astimezone(sm.ET).date() >= now.astimezone(sm.ET).date():
                        continue
                    if any(m(two[i], g["away"]) and m(two[1 - i], g["home"]) for m in (sm.team_match, sm.mascot_match) for i in (0, 1)):
                        return True
    except Exception:
        return False
    return False


def live_notes(notes, now=None):
    """The notes whose game is not over, order kept. The boards are read side by side first."""
    if not notes:
        return notes
    now = now or datetime.now(timezone.utc)
    try:
        from concurrent.futures import ThreadPoolExecutor
        want = {(str(n.get("sport") or "").upper(), d) for n in notes if isinstance(n, dict) for d in _days(n, now)}
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda w: sm.espn_scoreboard(*w), sorted(w for w in want if w[0] in sm.ESPN_PATH)))
    except Exception:
        pass
    return [n for n in notes if not (isinstance(n, dict) and over(n, now))]
