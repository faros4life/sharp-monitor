#!/usr/bin/env python3
"""BOARD MATCHING - independent verification (Peter, Dec 10 2026, item 3: "Independently verify the corrected Board matching
using canonical event IDs, league, game date and both teams. Matching one word from each team is not sufficient proof
that all incorrect matches have been eliminated.")

The two matchers under test use WORDS: respected.fixture_for (the backtest: Board alert -> OddsPapi fixture, corrected Dec
10) and board_move.board_match (the live BM1 watcher: Board alert -> The Odds API event). This script judges them with
an INDEPENDENT rule that uses no word overlap at all:

  canonical team  every team string -> ONE team id per league from a fixed table (full name, city, nickname, the
                  exchanges' "Los Angeles C" / "New York R" forms, abbreviations). A city two teams share ("Los
                  Angeles", "New York" where ambiguous) resolves to nothing - never a guess.
  truth           same league, the SAME unordered pair of team ids, and the same game date (starts within 6 hours).
  event ids       the exchange's own event id on each alert (Kalshi event ticker, Novig market, ProphetX event) and
                  the fixture id: one exchange event must map to ONE fixture across all its alerts.

Every alert lands in exactly one bucket per matcher: CORRECT, WRONG GAME (matched, truth says another game - the error
that matters), MISSED (truth found a fixture, the matcher none), NO FIXTURE (nothing to match in the universe) or
UNVERIFIABLE (a team name the table cannot resolve - counted, never assumed right). Read-only; counts and game names only.
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta

T = {  # league -> id -> aliases (lower case, punctuation removed). Nicknames are unique inside a league.
    "NBA": {
        "ATL": "atlanta hawks|atlanta|hawks|atl", "BOS": "boston celtics|boston|celtics|bos",
        "BKN": "brooklyn nets|brooklyn|nets|bkn|brk", "CHA": "charlotte hornets|charlotte|hornets|cha|cho",
        "CHI": "chicago bulls|chicago|bulls|chi", "CLE": "cleveland cavaliers|cleveland|cavaliers|cavs|cle",
        "DAL": "dallas mavericks|dallas|mavericks|mavs|dal", "DEN": "denver nuggets|denver|nuggets|den",
        "DET": "detroit pistons|detroit|pistons|det", "GSW": "golden state warriors|golden state|warriors|gsw|gs",
        "HOU": "houston rockets|houston|rockets|hou", "IND": "indiana pacers|indiana|pacers|ind",
        "LAC": "los angeles clippers|la clippers|los angeles c|clippers|lac",
        "LAL": "los angeles lakers|la lakers|los angeles l|lakers|lal",
        "MEM": "memphis grizzlies|memphis|grizzlies|mem", "MIA": "miami heat|miami|heat|mia",
        "MIL": "milwaukee bucks|milwaukee|bucks|mil", "MIN": "minnesota timberwolves|minnesota|timberwolves|wolves|min",
        "NOP": "new orleans pelicans|new orleans|pelicans|nop|no", "NYK": "new york knicks|new york|knicks|nyk|ny",
        "OKC": "oklahoma city thunder|oklahoma city|thunder|okc", "ORL": "orlando magic|orlando|magic|orl",
        "PHI": "philadelphia 76ers|philadelphia|76ers|sixers|phi", "PHX": "phoenix suns|phoenix|suns|phx|pho",
        "POR": "portland trail blazers|portland|trail blazers|blazers|por",
        "SAC": "sacramento kings|sacramento|kings|sac", "SAS": "san antonio spurs|san antonio|spurs|sas|sa",
        "TOR": "toronto raptors|toronto|raptors|tor", "UTA": "utah jazz|utah|jazz|uta|utah",
        "WAS": "washington wizards|washington|wizards|was|wsh"},
    "NHL": {
        "ANA": "anaheim ducks|anaheim|ducks|ana", "BOS": "boston bruins|boston|bruins|bos",
        "BUF": "buffalo sabres|buffalo|sabres|buf", "CGY": "calgary flames|calgary|flames|cgy",
        "CAR": "carolina hurricanes|carolina|hurricanes|car", "CHI": "chicago blackhawks|chicago|blackhawks|chi",
        "COL": "colorado avalanche|colorado|avalanche|col", "CBJ": "columbus blue jackets|columbus|blue jackets|cbj",
        "DAL": "dallas stars|dallas|stars|dal", "DET": "detroit red wings|detroit|red wings|det",
        "EDM": "edmonton oilers|edmonton|oilers|edm", "FLA": "florida panthers|florida|panthers|fla",
        "LAK": "los angeles kings|los angeles|la kings|kings|lak|la", "MIN": "minnesota wild|minnesota|wild|min",
        "MTL": "montreal canadiens|montreal|canadiens|mtl", "NSH": "nashville predators|nashville|predators|nsh",
        "NJD": "new jersey devils|new jersey|devils|njd|nj",
        "NYI": "new york islanders|new york i|islanders|nyi", "NYR": "new york rangers|new york r|rangers|nyr",
        "OTT": "ottawa senators|ottawa|senators|ott", "PHI": "philadelphia flyers|philadelphia|flyers|phi",
        "PIT": "pittsburgh penguins|pittsburgh|penguins|pit", "SJS": "san jose sharks|san jose|sharks|sjs|sj",
        "SEA": "seattle kraken|seattle|kraken|sea", "STL": "st louis blues|st louis|blues|stl",
        "TBL": "tampa bay lightning|tampa bay|lightning|tbl|tb", "TOR": "toronto maple leafs|toronto|maple leafs|tor",
        "UTA": "utah mammoth|utah hockey club|utah|mammoth|uta|utah", "VAN": "vancouver canucks|vancouver|canucks|van",
        "VGK": "vegas golden knights|vegas|golden knights|vgk|veg", "WSH": "washington capitals|washington|capitals|wsh|was",
        "WPG": "winnipeg jets|winnipeg|jets|wpg"},
    "NFL": {
        "ARI": "arizona cardinals|arizona|cardinals|ari", "ATL": "atlanta falcons|atlanta|falcons|atl",
        "BAL": "baltimore ravens|baltimore|ravens|bal", "BUF": "buffalo bills|buffalo|bills|buf",
        "CAR": "carolina panthers|carolina|panthers|car", "CHI": "chicago bears|chicago|bears|chi",
        "CIN": "cincinnati bengals|cincinnati|bengals|cin", "CLE": "cleveland browns|cleveland|browns|cle",
        "DAL": "dallas cowboys|dallas|cowboys|dal", "DEN": "denver broncos|denver|broncos|den",
        "DET": "detroit lions|detroit|lions|det", "GB": "green bay packers|green bay|packers|gb|gnb",
        "HOU": "houston texans|houston|texans|hou", "IND": "indianapolis colts|indianapolis|colts|ind",
        "JAX": "jacksonville jaguars|jacksonville|jaguars|jax|jac", "KC": "kansas city chiefs|kansas city|chiefs|kc|kan",
        "LV": "las vegas raiders|las vegas|raiders|lv|lvr",
        "LAC": "los angeles chargers|los angeles c|la chargers|chargers|lac",
        "LAR": "los angeles rams|los angeles r|la rams|rams|lar", "MIA": "miami dolphins|miami|dolphins|mia",
        "MIN": "minnesota vikings|minnesota|vikings|min", "NE": "new england patriots|new england|patriots|ne|nwe",
        "NO": "new orleans saints|new orleans|saints|no|nor",
        "NYG": "new york giants|new york g|giants|nyg", "NYJ": "new york jets|new york j|jets|nyj",
        "PHI": "philadelphia eagles|philadelphia|eagles|phi", "PIT": "pittsburgh steelers|pittsburgh|steelers|pit",
        "SEA": "seattle seahawks|seattle|seahawks|sea", "SF": "san francisco 49ers|san francisco|49ers|niners|sf|sfo",
        "TB": "tampa bay buccaneers|tampa bay|buccaneers|bucs|tb|tam", "TEN": "tennessee titans|tennessee|titans|ten",
        "WAS": "washington commanders|washington|commanders|was|wsh"},
}
ALIAS = {lg: {} for lg in T}
for lg, teams in T.items():
    for tid, al in teams.items():
        for a in al.split("|"):
            ALIAS[lg].setdefault(a, set()).add(tid)
SAME_DAY_H = 6


def norm(s):
    s = str(s or "").lower().replace("st.", "st").replace("&", " ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s)).strip()


def team_id(lg, s):
    """One canonical id, or None when the string names no team or could be two."""
    s = norm(s)
    if not s or lg not in ALIAS:
        return None
    hit = ALIAS[lg].get(s)
    if hit:
        return next(iter(hit)) if len(hit) == 1 else None
    # longest alias contained as whole words ("Boston Celtics Boston BOS" -> boston celtics)
    words = f" {s} "
    best, blen = set(), 0
    for a, ids in ALIAS[lg].items():
        if len(a) > 3 and f" {a} " in words:
            if len(a) > blen:
                best, blen = set(ids), len(a)
            elif len(a) == blen:
                best |= ids
    return next(iter(best)) if len(best) == 1 else None


def split_game(g):
    """'A @ B', 'A at B', 'A vs B', 'A vs. B: Total Points' -> (A, B)."""
    g = re.split(r":", str(g or ""))[0]
    parts = re.split(r"\s+(?:@|at|vs\.?|v)\s+", g.strip(), maxsplit=1)
    return (parts[0], parts[1]) if len(parts) == 2 else (None, None)


def alert_pair(a):
    lg = a.get("league")
    ts = a.get("teams") if isinstance(a.get("teams"), list) and len(a.get("teams")) == 2 else split_game(a.get("game"))
    ids = [team_id(lg, t) for t in ts]
    return frozenset(ids) if all(ids) and len(set(ids)) == 2 else None


def fixture_pair(lg, f):
    ids = []
    for n, p in ((f.get("n1"), f.get("p1")), (f.get("n2"), f.get("p2"))):
        i = team_id(lg, n) or team_id(lg, p)
        ids.append(i)
    return frozenset(ids) if all(ids) and len(set(ids)) == 2 else None


def tp(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def exch_event(a):
    """The exchange's own event id: Kalshi event ticker (market ticker minus the side), Novig market, ProphetX event."""
    ref = a.get("ref") or {}
    b = a.get("book")
    if b == "kalshi" and ref.get("market_ticker"):
        return "kalshi:" + str(ref["market_ticker"]).rsplit("-", 1)[0]
    if b == "novig" and ref.get("market_id"):
        return "novig:" + str(ref["market_id"])
    if b == "prophetx" and ref.get("px_event"):
        return "prophetx:" + str(ref["px_event"])
    return f"{b}:{a.get('key')}"


def truth_fixture(a, fx_by_lg):
    """(fixture id or None, reason). Canonical teams + same game date - no words."""
    pair = alert_pair(a)
    if not pair:
        return None, "unverifiable"
    st = tp(a.get("start_utc"))
    if not st:
        return None, "unverifiable"
    hits = [fid for fid, f in fx_by_lg.get(a.get("league"), [])
            if fixture_pair(a["league"], f) == pair and tp(f.get("start"))
            and abs((tp(f["start"]) - st).total_seconds()) <= SAME_DAY_H * 3600]
    if len(hits) > 1:
        return None, "two fixtures"
    return (hits[0], "ok") if hits else (None, "no fixture")


def judge(found, truth, why):
    if why == "unverifiable":
        return "UNVERIFIABLE"
    if found and truth and found == truth:
        return "CORRECT"
    if found and found != truth:
        return "WRONG GAME"
    if truth and not found:
        return "MISSED"
    return "NO FIXTURE"


FULL = {lg: {tid: al.split("|")[0].title() for tid, al in teams.items()} for lg, teams in T.items()}


def live_matches(a, fx_by_lg, official=True):
    """board_move.board_match against every fixture in the universe, as the live watcher would against its events.
    official=True names each team as The Odds API does (the official full name, e.g. "Los Angeles Clippers"), which is
    what the live watcher actually sees; False uses OddsPapi's names ("LA Clippers")."""
    import board_move as bm
    lg = a.get("league")
    out = []
    for fid, f in fx_by_lg.get(lg, []):
        n1, n2 = f.get("n1"), f.get("n2")
        if official:
            i1, i2 = team_id(lg, n1) or team_id(lg, f.get("p1")), team_id(lg, n2) or team_id(lg, f.get("p2"))
            n1, n2 = FULL[lg].get(i1, n1), FULL[lg].get(i2, n2)
        ev = {"home_team": n2, "away_team": n1, "commence_time": f.get("start")}
        if bm.board_match(a, ev, lg):
            out.append(fid)
    return out


def run(alerts, fx, leagues=("NBA", "NHL", "NFL"), markets=("total", "moneyline"), log=print):
    import respected as rm
    by_lg = defaultdict(list)
    for fid, f in fx.items():
        if f.get("lg") in leagues:
            by_lg[f["lg"]].append((fid, f))
    pop = [a for a in alerts if a.get("league") in leagues and a.get("market") in markets]
    res = {"backtest": Counter(), "live": Counter(), "live_oddspapi_names": Counter()}
    bad = {"backtest": [], "live": [], "live_oddspapi_names": []}
    ev_map, unver = defaultdict(set), Counter()
    for a in pop:
        truth, why = truth_fixture(a, by_lg)
        if why == "unverifiable":
            ts = a.get("teams") or split_game(a.get("game"))
            for t in ts or []:
                if not team_id(a.get("league"), t):
                    unver[(a.get("league"), t)] += 1
        m = rm.fixture_for(a, by_lg)
        fb = m[0] if m else None
        jb = judge(fb, truth, why)
        res["backtest"][jb] += 1
        if fb:
            ev_map[exch_event(a)].add(fb)
        lj = {}
        for key, off in (("live", True), ("live_oddspapi_names", False)):
            lm = live_matches(a, by_lg, off)
            if len(lm) > 1:
                jl = "AMBIGUOUS" if truth in lm else "WRONG GAME"
            else:
                jl = judge(lm[0] if lm else None, truth, why)
            res[key][jl] += 1
            lj[key] = (jl, lm)
        for k, j, got in (("backtest", jb, fb), ("live", *lj["live"]), ("live_oddspapi_names", *lj["live_oddspapi_names"])):
            if j in ("WRONG GAME", "MISSED", "AMBIGUOUS"):
                bad[k].append((j, a.get("league"), a.get("book"), a.get("game"), str(a.get("start_utc"))[:16],
                               [(fx[g].get("n1"), fx[g].get("n2"), str(fx[g].get("start"))[:16]) for g in
                                (got if isinstance(got, list) else [got]) if g],
                               (fx[truth].get("n1"), fx[truth].get("n2")) if truth else None))
    multi = {e: s for e, s in ev_map.items() if len(s) > 1}
    log(f"BOARD MATCHING - independent verification ({len(pop)} Board alerts: {'/'.join(leagues)}, "
        f"{'/'.join(markets)}; {sum(len(v) for v in by_lg.values())} fixtures in the universe)")
    log("  truth = canonical team ids (both teams) + league + same game date (starts within 6 h); no word overlap")
    for k, lab in (("backtest", "BACKTEST matcher (respected.fixture_for, corrected Dec 10; OddsPapi names)"),
                   ("live", "LIVE matcher (board_move.board_match; every fixture as a candidate, The Odds API's full names)"),
                   ("live_oddspapi_names", "LIVE matcher on OddsPapi's names (cross-check)")):
        c = res[k]
        log(f"  {lab}: " + ", ".join(f"{x} {c[x]}" for x in ("CORRECT", "WRONG GAME", "AMBIGUOUS", "MISSED", "NO FIXTURE",
                                                             "UNVERIFIABLE") if c[x] or x in ("CORRECT", "WRONG GAME")))
    log(f"  exchange events mapped to more than one fixture by the backtest matcher: {len(multi)}")
    for e, s in list(multi.items())[:10]:
        log(f"    {e}: {sorted(s)}")
    for k in ("backtest", "live", "live_oddspapi_names"):
        log(f"  {k} disagreements ({len(bad[k])}):")
        for row in bad[k][:40]:
            log("    " + " | ".join(str(x) for x in row))
    if unver:
        log(f"  team strings the table could not resolve ({sum(unver.values())} alert sides): "
            + ", ".join(f"{lg} '{t}' x{n}" for (lg, t), n in unver.most_common(15)))
    return res, bad, multi, unver


def flags_check(rows, alerts, log=print):
    """The live BM1 flags: was each flag's Board money on the SAME game (canonical teams + date)?"""
    out = Counter()
    for r in rows:
        bt = tp(r.get("board_utc"))
        cand = [a for a in alerts if a.get("league") == r.get("league") and tp(a.get("alerted_utc")) == bt
                and a.get("book") == r.get("board_book")]
        a, h = (r.get("game") or "").split(" @ ", 1) if " @ " in (r.get("game") or "") else (None, None)
        fpair = frozenset([team_id(r.get("league"), a), team_id(r.get("league"), h)])
        ok = [x for x in cand if alert_pair(x) == fpair and tp(x.get("start_utc"))
              and abs((tp(x["start_utc"]) - tp(r["start_utc"])).total_seconds()) <= SAME_DAY_H * 3600]
        v = "CORRECT" if ok else ("WRONG GAME" if cand else "ALERT NOT FOUND")
        out[v] += 1
        log(f"    flag {r.get('utc', '')[:16]} {r.get('league')} {r.get('game')} {r.get('market')} {r.get('side')}: {v}"
            + (f" (board: {cand[0].get('game')})" if cand and not ok else ""))
    log("  live BM1 flags: " + ", ".join(f"{k} {v}" for k, v in out.items()))
    return out


def main():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import fair_replay as fr
    alerts = []
    for p in ("liquidity/alerts.json",):
        d = json.load(open(p))
        alerts += d if isinstance(d, list) else (d.get("alerts") or [])
    fx = fr.fixtures()
    run(alerts, fx)
    rows = [json.loads(x) for x in open("board_move_plays.jsonl") if x.strip()]
    flags_check(rows, alerts)


if __name__ == "__main__":
    main()
