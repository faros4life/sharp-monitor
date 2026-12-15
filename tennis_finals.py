"""Dec 14 research: tennis results from ESPN's free scoreboard, for total-games, game-handicap and (Dec 15) match-winner grading.
result(tour, home, away, start_iso, mtype, side_name_or_OverUnder, line) -> 'W'/'L'/'P'/None. Never raises."""
import json
import re
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

_DAY = {}
_WIN = {}   # (tour, day, name) -> per-set games (Dec 15: moneyline grading by sets won; ESPN's own "winner" flag reads False for both)


def _n(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return [w for w in re.findall(r"[a-z]+", s) if len(w) > 1]


def _same(a, b):
    a, b = _n(a), _n(b)
    return bool(a and b and a[-1] == b[-1] and (a[0][0] == b[0][0]))


def _matches(tour, day):
    k = (tour, day)
    if k in _DAY:
        return _DAY[k]
    out = []
    try:
        q = urllib.parse.urlencode({"dates": day.replace("-", ""), "limit": "1000"})
        req = urllib.request.Request(f"https://site.api.espn.com/apis/site/v2/sports/tennis/{tour}/scoreboard?{q}",
                                     headers={"User-Agent": "Mozilla/5.0"})
        d = json.loads(urllib.request.urlopen(req, timeout=25).read().decode())
        for ev in d.get("events") or []:
            for grp in ev.get("groupings") or [{"competitions": ev.get("competitions") or []}]:
                for c in grp.get("competitions") or []:
                    if not ((c.get("status") or {}).get("type") or {}).get("completed"):
                        continue
                    ps = []
                    for cp in c.get("competitors") or []:
                        nm = (cp.get("athlete") or {}).get("displayName") or (cp.get("team") or {}).get("displayName")
                        games = sum(int(float(x.get("value") or 0)) for x in cp.get("linescores") or [])
                        ps.append((nm, games))
                        _WIN[(tour, day, nm)] = [int(float(x.get("value") or 0)) for x in cp.get("linescores") or []]
                    note = json.dumps(c.get("notes") or "") + json.dumps((c.get("status") or {}).get("type") or {})
                    if len(ps) == 2 and not re.search(r"retir|walkover|w/o|default", note, re.I):
                        out.append(ps)
    except Exception:
        pass
    _DAY[k] = out
    return out


def result(tour, home, away, start_iso, mtype, side, line):
    try:
        st = datetime.fromisoformat(str(start_iso).replace("Z", "+00:00"))
        for off in (0, 1, -1):
            day = (st + timedelta(days=off)).strftime("%Y-%m-%d")
            for (n1, g1), (n2, g2) in _matches(tour, day):
                if _same(n1, home) and _same(n2, away):
                    gh, ga = g1, g2
                elif _same(n1, away) and _same(n2, home):
                    gh, ga = g2, g1
                else:
                    continue
                if mtype == "h2h":   # Dec 15: match winner by sets won (retirements/walkovers already dropped)
                    me, op = (n1, n2) if _same(n1, side) else (n2, n1)
                    a, b = _WIN.get((tour, day, me)), _WIN.get((tour, day, op))
                    if not a or not b or len(a) != len(b):
                        return None
                    sw = sum(x > y for x, y in zip(a, b)) - sum(y > x for x, y in zip(a, b))
                    return "W" if sw > 0 else ("L" if sw < 0 else None)
                if mtype == "totals":
                    d = (gh + ga - line) if str(side).startswith("Over") else (line - gh - ga)
                else:
                    mine, theirs = (gh, ga) if _same(side, home) else (ga, gh)
                    d = mine + line - theirs
                return "W" if d > 1e-9 else ("L" if d < -1e-9 else "P")
    except Exception:
        return None
    return None
