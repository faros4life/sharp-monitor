"""Dec 10 (Peter, item 3): the independent Board-matching check - canonical teams, league, date; no word overlap."""
import sys

import board_match_verify as bv

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


ok("every team in each league has an id (30 NBA, 32 NHL, 32 NFL)", [len(bv.T[l]) for l in ("NBA", "NHL", "NFL")] == [30, 32, 32])
ok("Kalshi's 'Los Angeles C' is the Clippers in the NBA, the Chargers in the NFL",
   (bv.team_id("NBA", "Los Angeles C"), bv.team_id("NFL", "Los Angeles C")) == ("LAC", "LAC"))
ok("OddsPapi's 'LA Clippers' is the Clippers", bv.team_id("NBA", "LA Clippers") == "LAC")
ok("a bare 'Los Angeles' in the NFL is two teams: unresolved, never guessed", bv.team_id("NFL", "Los Angeles") is None)
ok("'Los Angeles' in the NHL is the Kings (one team)", bv.team_id("NHL", "Los Angeles") == "LAK")
ok("'New York R' / 'New York I' are the Rangers / Islanders", (bv.team_id("NHL", "New York R"), bv.team_id("NHL", "New York I"))
   == ("NYR", "NYI"))
ok("same nickname, different league: Kings / Panthers / Jets", (bv.team_id("NBA", "Kings"), bv.team_id("NHL", "Kings"),
   bv.team_id("NHL", "Panthers"), bv.team_id("NFL", "Panthers"), bv.team_id("NHL", "Jets"), bv.team_id("NFL", "Jets"))
   == ("SAC", "LAK", "FLA", "CAR", "WPG", "NYJ"))
ok("'St. Louis Blues' and OddsPapi's 'Boston Celtics Boston BOS' resolve",
   (bv.team_id("NHL", "St. Louis Blues"), bv.team_id("NBA", "Boston Celtics Boston BOS")) == ("STL", "BOS"))
ok("game text split: '@', 'at', 'vs', ': Total Points'", (bv.split_game("A @ B"), bv.split_game("A at B"),
   bv.split_game("Los Angeles C vs Minnesota: Total Points")) == (("A", "B"), ("A", "B"), ("Los Angeles C", "Minnesota")))
fx = {"f1": {"lg": "NBA", "n1": "Minnesota Timberwolves", "n2": "LA Clippers", "start": "2026-12-07T00:00:00Z"},
      "f2": {"lg": "NBA", "n1": "Los Angeles Lakers", "n2": "Oklahoma City Thunder", "start": "2026-12-07T00:30:00Z"}}
by = {"NBA": list(fx.items())}
a = {"league": "NBA", "teams": ["Los Angeles C", "Minnesota"], "game": "Los Angeles C vs Minnesota",
     "start_utc": "2026-12-07T00:00:00Z", "market": "total"}
ok("truth: Clippers @ Timberwolves, not the Lakers game the same night", bv.truth_fixture(a, by) == ("f1", "ok"))
ok("judge: a match on the other game is WRONG GAME", bv.judge("f2", "f1", "ok") == "WRONG GAME")
ok("judge: nothing found where truth has one is MISSED", bv.judge(None, "f1", "ok") == "MISSED")
ok("an unresolvable team is UNVERIFIABLE, never counted correct",
   bv.judge("f1", None, bv.truth_fixture(dict(a, teams=["Los Angeles", "Minnesota"], league="NFL"), by)[1]) == "UNVERIFIABLE")
ok("live matcher with official names finds the Clippers game, and only it", bv.live_matches(a, by, True) == ["f1"],
   bv.live_matches(a, by, True))
ok("exchange event id: Kalshi event ticker without the side", bv.exch_event({"book": "kalshi", "ref": {
    "market_ticker": "KXNBAGAME-26DEC06LACMIN-LAC"}}) == "kalshi:KXNBAGAME-26DEC06LACMIN")

import respected as rm
fxb = {"NBA": [("f1", {"lg": "NBA", "n1": "Minnesota Timberwolves", "n2": "LA Clippers", "start": "2026-12-07T00:00:00Z"})]}
ok("backtest matcher: Kalshi 'Los Angeles C' finds OddsPapi's 'LA Clippers' (was missed: all 44 Clippers alerts)",
   (rm.fixture_for({"league": "NBA", "game": "Los Angeles C vs Minnesota: Total Points", "start_utc": "2026-12-07T00:00:00Z"},
                   fxb) or [None])[0] == "f1")
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
